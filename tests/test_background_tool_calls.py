"""Tests for non-blocking tool calls within one assistant message."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from tests.mocks import TEST_TURN_CONFIG, MockLLMProvider
from toddler.agent.events import (
    AgentCancelled,
    AgentEvent,
    AgentPaused,
    ToolBackgrounded,
    ToolCallEnd,
    ToolCallStart,
)
from toddler.agent.loop import AgentLoop
from toddler.config.settings import Settings
from toddler.context.manager import ContextManager
from toddler.llm import LLMResponse, Message, MessageBlock, TokenUsage
from toddler.tools.base import BaseTool, ToolResult
from toddler.tools.builtin.files import EditFile, ReadFile, WriteFile
from toddler.tools.builtin.git import (
    GitBranch,
    GitCommit,
    GitDiff,
    GitLog,
    GitStatus,
)
from toddler.tools.builtin.plan import EnterPlanModeTool, ProposePlanTool
from toddler.tools.builtin.question import QuestionTool
from toddler.tools.builtin.search import Glob, Grep
from toddler.tools.builtin.shell import Shell
from toddler.tools.builtin.todo import TodoWriteTool
from toddler.tools.manager import ToolManager
from toddler.tools.policy import (
    ActionType,
    FileScopePolicy,
    Permission,
    PermissionMode,
    RiskLevel,
)
from toddler.tools.prompts import PromptAnswer
from toddler.tools.registry import ToolRegistry

_DEFAULT_PERMISSION = Permission(ActionType.READ, RiskLevel.SAFE)


class ControlledTool(BaseTool):
    """A configurable async tool gated on an event, for overlap proofs."""

    def __init__(
        self,
        name: str,
        log: list[str] | None = None,
        *,
        permission: Permission = _DEFAULT_PERMISSION,
        backgroundable: bool = True,
        path_params: tuple[str, ...] = (),
    ) -> None:
        self.name = name
        self.description = f"Controlled {name}"
        self.parameters = {
            "type": "object",
            "properties": {"key": {"type": "string"}},
        }
        self.permission = permission
        self.backgroundable = backgroundable
        self.path_params = path_params
        self.log = log if log is not None else []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.calls: list[str] = []
        self._entered_keys: dict[str, asyncio.Event] = {}

    def entered_event(self, key: str) -> asyncio.Event:
        return self._entered_keys.setdefault(key, asyncio.Event())

    async def execute(self, **kwargs) -> ToolResult:
        key = str(kwargs.get("key", self.name))
        self.calls.append(key)
        self.log.append(f"start:{key}")
        self.entered.set()
        self.entered_event(key).set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            self.log.append(f"cancelled:{key}")
            raise
        self.log.append(f"end:{key}")
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"done:{key}",
        )


def _calls_response(*calls: tuple[str, str, dict]) -> LLMResponse:
    blocks = [
        MessageBlock.tool_use_block(call_id, name, params)
        for call_id, name, params in calls
    ]
    return LLMResponse(
        messages=[Message.assistant(blocks)],
        stop_reason="tool_use",
        usage=TokenUsage(input_tokens=10, output_tokens=5),
    )


def _text_response(text: str = "Done") -> LLMResponse:
    return LLMResponse(
        messages=[Message.assistant([MessageBlock.content_block(text)])],
        stop_reason="end_turn",
        usage=TokenUsage(input_tokens=10, output_tokens=5),
    )


def _make_loop(
    tools: list[BaseTool],
    responses: list[LLMResponse],
    *,
    scope_policy: FileScopePolicy | None = None,
):
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    llm = MockLLMProvider(responses)
    ctx = ContextManager(llm, config=TEST_TURN_CONFIG)
    ctx.load([])
    loop = AgentLoop(
        llm,
        ToolManager(registry, scope_policy=scope_policy),
        Settings(),
        context=ctx,
    )
    return loop, llm, ctx


def _result_blocks(llm: MockLLMProvider) -> list[MessageBlock]:
    """The tool-result blocks sent on the request after the tool round."""
    blocks: list[MessageBlock] = []
    for message in llm.messages_history[1]:
        if message.role != "tool":
            continue
        blocks.extend(
            block
            for block in message.blocks
            if block.type == "tool_result"
        )
    return blocks


class _Turn:
    """Drive one loop run in a task and wait on matching events."""

    def __init__(self, loop: AgentLoop) -> None:
        self.loop = loop
        self.events: list[AgentEvent] = []
        self._waiters: list[
            tuple[Callable[[AgentEvent], bool], asyncio.Event]
        ] = []
        self.task = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        async for event in self.loop.run(
            "test", config=TEST_TURN_CONFIG,
        ):
            self.events.append(event)
            for predicate, waiter in list(self._waiters):
                if predicate(event):
                    waiter.set()

    async def wait_event(
        self,
        predicate: Callable[[AgentEvent], bool],
        *,
        timeout: float = 5.0,
    ) -> AgentEvent:
        for event in self.events:
            if predicate(event):
                return event
        waiter = asyncio.Event()
        self._waiters.append((predicate, waiter))
        await asyncio.wait_for(waiter.wait(), timeout)
        return next(e for e in self.events if predicate(e))


# ---------------------------------------------------------------------------
# Sequential default and background detach
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_default_remains_sequential():
    log: list[str] = []
    first = ControlledTool("first", log)
    second = ControlledTool("second", log)
    second.release.set()
    loop, llm, _ctx = _make_loop(
        [first, second],
        [
            _calls_response(
                ("c1", "first", {"key": "one"}),
                ("c2", "second", {"key": "two"}),
            ),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(first.entered.wait(), 5)
    assert log == ["start:one"]
    first.release.set()
    await asyncio.wait_for(turn.task, 5)

    assert log == ["start:one", "end:one", "start:two", "end:two"]
    ends = [e for e in turn.events if isinstance(e, ToolCallEnd)]
    assert [e.tool_id for e in ends] == ["c1", "c2"]
    assert not any(isinstance(e, ToolBackgrounded) for e in turn.events)


@pytest.mark.asyncio
async def test_background_unblocks_next_call_and_orders_results():
    log: list[str] = []
    first = ControlledTool("first", log)
    second = ControlledTool("second", log)
    second.release.set()
    loop, llm, _ctx = _make_loop(
        [first, second],
        [
            _calls_response(
                ("c1", "first", {"key": "one"}),
                ("c2", "second", {"key": "two"}),
            ),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(first.entered.wait(), 5)

    assert loop.background_tool_call("c1") is True
    assert loop.background_tool_call("c1") is False
    assert loop.background_tool_call("missing") is False

    await turn.wait_event(
        lambda e: isinstance(e, ToolCallEnd) and e.tool_id == "c2",
    )
    assert log == ["start:one", "start:two", "end:two"]
    assert not any(
        isinstance(e, ToolCallEnd) and e.tool_id == "c1"
        for e in turn.events
    )
    backgrounded = [
        e for e in turn.events if isinstance(e, ToolBackgrounded)
    ]
    assert [(e.tool_id, e.tool_name) for e in backgrounded] == [
        ("c1", "first"),
    ]
    start = next(
        e for e in turn.events if isinstance(e, ToolCallStart)
    )
    assert start.backgroundable is True

    first.release.set()
    await asyncio.wait_for(turn.task, 5)

    assert log == ["start:one", "start:two", "end:two", "end:one"]
    ends = {
        e.tool_id: e for e in turn.events if isinstance(e, ToolCallEnd)
    }
    assert ends["c1"].result.output == "done:one"
    assert ends["c2"].result.output == "done:two"
    blocks = _result_blocks(llm)
    assert [b.tool_id for b in blocks] == ["c1", "c2"]
    assert [b.tool_result_content for b in blocks] == [
        "done:one", "done:two",
    ]


@pytest.mark.asyncio
async def test_background_completion_emitted_while_later_call_runs():
    log: list[str] = []
    first = ControlledTool("first", log)
    second = ControlledTool("second", log)
    loop, _llm, _ctx = _make_loop(
        [first, second],
        [
            _calls_response(
                ("c1", "first", {"key": "one"}),
                ("c2", "second", {"key": "two"}),
            ),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(first.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True
    await asyncio.wait_for(second.entered.wait(), 5)

    first.release.set()
    await turn.wait_event(
        lambda e: isinstance(e, ToolCallEnd) and e.tool_id == "c1",
    )
    assert not any(
        isinstance(e, ToolCallEnd) and e.tool_id == "c2"
        for e in turn.events
    )

    second.release.set()
    await asyncio.wait_for(turn.task, 5)
    ends = [e for e in turn.events if isinstance(e, ToolCallEnd)]
    assert [e.tool_id for e in ends] == ["c1", "c2"]


# ---------------------------------------------------------------------------
# Mutation locks while backgrounded
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_backgrounded_mutations_serialize_on_same_path(tmp_path):
    log: list[str] = []
    writer = ControlledTool(
        "writer", log,
        permission=Permission(ActionType.WRITE, RiskLevel.MUTATING),
        path_params=("file_path",),
    )
    path = str(tmp_path / "shared.txt")
    loop, _llm, _ctx = _make_loop(
        [writer],
        [
            _calls_response(
                ("c1", "writer", {"file_path": path, "key": "one"}),
                ("c2", "writer", {"file_path": path, "key": "two"}),
            ),
            _text_response(),
        ],
        scope_policy=FileScopePolicy(tmp_path),
    )
    loop.set_permission_mode(PermissionMode.AUTO)
    turn = _Turn(loop)
    await asyncio.wait_for(writer.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True

    await turn.wait_event(
        lambda e: isinstance(e, ToolCallStart) and e.tool_id == "c2",
    )
    await asyncio.sleep(0)
    assert log == ["start:one"]
    assert not writer.entered_event("two").is_set()

    writer.release.set()
    await asyncio.wait_for(turn.task, 5)
    assert log == ["start:one", "end:one", "start:two", "end:two"]
    ends = {
        e.tool_id: e for e in turn.events if isinstance(e, ToolCallEnd)
    }
    assert ends["c1"].result.success
    assert ends["c2"].result.success


@pytest.mark.asyncio
async def test_backgrounded_mutations_overlap_on_disjoint_paths(tmp_path):
    log: list[str] = []
    writer = ControlledTool(
        "writer", log,
        permission=Permission(ActionType.WRITE, RiskLevel.MUTATING),
        path_params=("file_path",),
    )
    loop, _llm, _ctx = _make_loop(
        [writer],
        [
            _calls_response(
                (
                    "c1", "writer",
                    {"file_path": str(tmp_path / "a.txt"), "key": "one"},
                ),
                (
                    "c2", "writer",
                    {"file_path": str(tmp_path / "b.txt"), "key": "two"},
                ),
            ),
            _text_response(),
        ],
        scope_policy=FileScopePolicy(tmp_path),
    )
    loop.set_permission_mode(PermissionMode.AUTO)
    turn = _Turn(loop)
    await asyncio.wait_for(writer.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True

    await asyncio.wait_for(writer.entered_event("two").wait(), 5)
    assert log == ["start:one", "start:two"]

    writer.release.set()
    await asyncio.wait_for(turn.task, 5)
    assert log[:2] == ["start:one", "start:two"]
    assert set(log[2:]) == {"end:one", "end:two"}


@pytest.mark.asyncio
async def test_cancelling_turn_releases_held_and_waiting_locks(tmp_path):
    log: list[str] = []
    writer = ControlledTool(
        "writer", log,
        permission=Permission(ActionType.WRITE, RiskLevel.MUTATING),
        path_params=("file_path",),
    )
    path = str(tmp_path / "shared.txt")
    loop, _llm, ctx = _make_loop(
        [writer],
        [
            _calls_response(
                ("c1", "writer", {"file_path": path, "key": "one"}),
                ("c2", "writer", {"file_path": path, "key": "two"}),
            ),
            _text_response(),
        ],
        scope_policy=FileScopePolicy(tmp_path),
    )
    loop.set_permission_mode(PermissionMode.AUTO)
    turn = _Turn(loop)
    await asyncio.wait_for(writer.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True
    await turn.wait_event(
        lambda e: isinstance(e, ToolCallStart) and e.tool_id == "c2",
    )
    await asyncio.sleep(0)
    assert log == ["start:one"]

    turn.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn.task
    await asyncio.wait_for(writer.cancelled.wait(), 5)
    assert log == ["start:one", "cancelled:one"]
    dangling = ctx.mark_turn_cancelled()
    assert {block.tool_id for block in dangling} == {"c1", "c2"}
    assert not loop._tools._path_locks._active


# ---------------------------------------------------------------------------
# Permission pauses
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_background_rejected_at_gate_then_accepted_after_approval():
    gate = ControlledTool(
        "gate", [] , permission=Permission(ActionType.WRITE, RiskLevel.MUTATING),
    )
    loop, _llm, _ctx = _make_loop(
        [gate],
        [
            _calls_response(("c1", "gate", {"key": "g"})),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await turn.wait_event(
        lambda e: isinstance(e, AgentPaused) and e.tool_id == "c1",
    )
    assert loop.background_tool_call("c1") is False
    assert loop.answer_tool_call("c1", [PromptAnswer(choice=0)]) is True
    await asyncio.wait_for(gate.entered.wait(), 5)

    assert loop.background_tool_call("c1") is True
    await turn.wait_event(
        lambda e: isinstance(e, ToolBackgrounded) and e.tool_id == "c1",
    )
    gate.release.set()
    await asyncio.wait_for(turn.task, 5)

    ends = [e for e in turn.events if isinstance(e, ToolCallEnd)]
    assert len(ends) == 1
    assert ends[0].result.success


@pytest.mark.asyncio
async def test_next_call_pauses_while_background_task_runs():
    log: list[str] = []
    first = ControlledTool("first", log)
    gate = ControlledTool("gate", log, permission=Permission(ActionType.WRITE, RiskLevel.MUTATING))
    gate.release.set()
    loop, _llm, _ctx = _make_loop(
        [first, gate],
        [
            _calls_response(
                ("c1", "first", {"key": "one"}),
                ("c2", "gate", {"key": "two"}),
            ),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(first.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True

    paused = await turn.wait_event(
        lambda e: isinstance(e, AgentPaused) and e.tool_id == "c2",
    )
    assert paused.tool_id == "c2"
    assert "end:one" not in log
    assert not first.cancelled.is_set()

    assert loop.answer_tool_call("c2", [PromptAnswer(choice=0)]) is True
    await turn.wait_event(
        lambda e: isinstance(e, ToolCallEnd) and e.tool_id == "c2",
    )
    assert "end:one" not in log

    first.release.set()
    await asyncio.wait_for(turn.task, 5)
    ends = {
        e.tool_id: e for e in turn.events if isinstance(e, ToolCallEnd)
    }
    assert ends["c1"].result.success
    assert ends["c2"].result.success


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def test_only_eligible_tools_are_backgroundable():
    # Off by default: control tools, pure interaction, and local mutators
    # do not opt in.
    assert BaseTool.backgroundable is False
    for tool_cls in (
        EnterPlanModeTool,
        ProposePlanTool,
        TodoWriteTool,
        QuestionTool,
        WriteFile,
        EditFile,
        GitCommit,
        GitBranch,
    ):
        assert tool_cls.backgroundable is False
    # Only the read-only tools and Shell opt in.
    for tool_cls in (
        ReadFile, Shell, Grep, Glob, GitStatus, GitDiff, GitLog,
    ):
        assert tool_cls.backgroundable is True


@pytest.mark.asyncio
async def test_non_backgroundable_tool_rejects_detach():
    fixed = ControlledTool(
        "fixed", [], backgroundable=False,
    )
    loop, _llm, _ctx = _make_loop(
        [fixed],
        [
            _calls_response(("c1", "fixed", {"key": "x"})),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(fixed.entered.wait(), 5)
    start = next(
        e for e in turn.events if isinstance(e, ToolCallStart)
    )
    assert start.backgroundable is False
    assert loop.background_tool_call("c1") is False
    fixed.release.set()
    await asyncio.wait_for(turn.task, 5)
    assert not any(isinstance(e, ToolBackgrounded) for e in turn.events)


# ---------------------------------------------------------------------------
# Cancellation and declined pauses
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_cancels_current_and_background_tasks():
    log: list[str] = []
    first = ControlledTool("first", log)
    second = ControlledTool("second", log)
    loop, _llm, ctx = _make_loop(
        [first, second],
        [
            _calls_response(
                ("c1", "first", {"key": "one"}),
                ("c2", "second", {"key": "two"}),
            ),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(first.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True
    await asyncio.wait_for(second.entered.wait(), 5)

    turn.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn.task
    await asyncio.wait_for(
        asyncio.gather(
            first.cancelled.wait(), second.cancelled.wait(),
        ),
        5,
    )
    dangling = ctx.mark_turn_cancelled()
    assert {block.tool_id for block in dangling} == {"c1", "c2"}
    assert loop.background_tool_call("c1") is False


@pytest.mark.asyncio
async def test_declining_pause_cancels_background_and_answers_all_calls():
    log: list[str] = []
    first = ControlledTool("first", log)
    gate = ControlledTool("gate", log, permission=Permission(ActionType.WRITE, RiskLevel.MUTATING))
    third = ControlledTool("third", log)
    third.release.set()
    loop, llm, ctx = _make_loop(
        [first, gate, third],
        [
            _calls_response(
                ("c1", "first", {"key": "one"}),
                ("c2", "gate", {"key": "two"}),
                ("c3", "third", {"key": "three"}),
            ),
            _text_response(),
        ],
    )
    turn = _Turn(loop)
    await asyncio.wait_for(first.entered.wait(), 5)
    assert loop.background_tool_call("c1") is True

    await turn.wait_event(
        lambda e: isinstance(e, AgentPaused) and e.tool_id == "c2",
    )
    assert not first.cancelled.is_set()
    assert loop.answer_tool_call("c2", None) is True
    await asyncio.wait_for(turn.task, 5)

    assert first.cancelled.is_set()
    assert third.calls == []
    ends = {
        e.tool_id: e for e in turn.events if isinstance(e, ToolCallEnd)
    }
    assert set(ends) == {"c1", "c2", "c3"}
    assert "Not executed" in ends["c1"].result.error
    assert "cancelled" in ends["c2"].result.error.lower()
    assert "Not executed" in ends["c3"].result.error
    cancelled = [
        e for e in turn.events if isinstance(e, AgentCancelled)
    ]
    assert len(cancelled) == 1
    assert cancelled[0].tool_id == "c2"
    assert llm.call_count == 1

    ids = [
        block.tool_id
        for message in ctx.messages
        if message.role == "tool"
        for block in message.blocks
    ]
    assert ids == ["c1", "c2", "c3"]

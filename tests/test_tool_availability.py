"""Tool availability — declarations, the policy, executor enforcement, and
the prefix-cache invariant.

Every tool is registered in every mode.  The policy is what refuses a call
the current mode does not allow, and the properties tested here are what
keep the serialized tools block stable for the provider's prefix cache.
"""

from __future__ import annotations

import pytest

from tests.mocks import text_response, tool_use_response
from toddler.agent.events import AgentPaused
from toddler.agent.state import AgentState
from toddler.config.settings import Settings
from toddler.context.builder import _EXECUTE_ONLY_TOOLS, _PLAN_ONLY_TOOLS
from toddler.llm.base import BaseLLMProvider
from toddler.session.database import SQLiteDatabase
from toddler.session.manager import SessionManager
from toddler.session.storage import StorageManager
from toddler.tools import create_default_registry
from toddler.tools.base import (
    ALL_MODES,
    AgentMode,
    BaseTool,
    ToolCall,
    ToolResult,
)
from toddler.tools.builtin.plan import ENTER_PLAN_MODE_NAME, PROPOSE_PLAN_NAME
from toddler.tools.builtin.todo import TODO_TOOL_NAME, TodoItem, TodoStatus
from toddler.tools.manager import (
    MAX_PLAN_ENTRIES_PER_TURN,
    ToolAvailabilityPolicy,
    ToolDecision,
    ToolManager,
)
from toddler.tools.policy import ActionType, Decision, Permission, RiskLevel
from toddler.tools.prompts import PromptAnswer


def _registry():
    return create_default_registry()


def _state(
    *, mode: AgentMode = AgentMode.EXECUTE,
    open_todos: bool = False, entries: int = 0,
) -> AgentState:
    state = AgentState(mode=mode)
    if open_todos:
        state.todos.replace((TodoItem("open", TodoStatus.PENDING),))
    state.plan_entries = entries
    return state


def _policy(registry) -> ToolAvailabilityPolicy:
    return ToolAvailabilityPolicy(registry)


# ---------------------------------------------------------------------------
# Declarations
# ---------------------------------------------------------------------------


def test_exactly_the_three_session_tools_are_mode_restricted():
    registry = _registry()
    restricted = {
        tool.name for tool in registry.list_all()
        if tool.available_modes != ALL_MODES
    }
    assert restricted == {
        ENTER_PLAN_MODE_NAME, PROPOSE_PLAN_NAME, TODO_TOOL_NAME,
    }


def test_every_other_tool_is_available_in_both_modes():
    registry = _registry()
    for tool in registry.list_all():
        if tool.name in {
            ENTER_PLAN_MODE_NAME, PROPOSE_PLAN_NAME, TODO_TOOL_NAME,
        }:
            continue
        assert tool.available_modes == ALL_MODES, tool.name


def test_the_static_prompt_lists_match_the_catalog():
    """The prompt's tool table and the declarations cannot drift apart."""
    registry = _registry()
    execute_only = {
        tool.name for tool in registry.list_all()
        if tool.available_modes == frozenset({AgentMode.EXECUTE})
    }
    plan_only = {
        tool.name for tool in registry.list_all()
        if tool.available_modes == frozenset({AgentMode.PLAN})
    }
    assert execute_only == set(_EXECUTE_ONLY_TOOLS)
    assert plan_only == set(_PLAN_ONLY_TOOLS)


# ---------------------------------------------------------------------------
# Policy matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", [tool.name for tool in _registry().list_all()],
)
def test_execute_allows_every_tool_except_propose_plan(name):
    reason = _policy(_registry()).unavailable_reason(
        name, _state(mode=AgentMode.EXECUTE),
    )
    if name == PROPOSE_PLAN_NAME:
        assert reason is not None
        assert "not available in EXECUTE mode" in reason
    else:
        assert reason is None


@pytest.mark.parametrize(
    "name", [tool.name for tool in _registry().list_all()],
)
def test_plan_refuses_the_execute_only_tools(name):
    reason = _policy(_registry()).unavailable_reason(
        name, _state(mode=AgentMode.PLAN),
    )
    if name in {ENTER_PLAN_MODE_NAME, TODO_TOOL_NAME}:
        assert reason is not None
        assert "not available in PLAN mode" in reason
    else:
        assert reason is None


def test_an_unknown_tool_is_left_to_the_executor():
    assert _policy(_registry()).unavailable_reason(
        "no_such_tool", _state(),
    ) is None


def test_enter_plan_mode_is_refused_while_todos_are_open():
    reason = _policy(_registry()).unavailable_reason(
        ENTER_PLAN_MODE_NAME, _state(open_todos=True),
    )
    assert reason is not None
    assert "unfinished items" in reason
    assert "todo_write([])" in reason


def test_enter_plan_mode_allows_an_empty_or_completed_list():
    # The "completed" case is has_unfinished_todos's answer — an
    # all-completed list is not open (see tests/test_tools_todo.py).
    reason = _policy(_registry()).unavailable_reason(
        ENTER_PLAN_MODE_NAME, _state(open_todos=False),
    )
    assert reason is None


def test_enter_plan_mode_is_capped_to_one_entry_per_turn():
    reason = _policy(_registry()).unavailable_reason(
        ENTER_PLAN_MODE_NAME,
        _state(entries=MAX_PLAN_ENTRIES_PER_TURN),
    )
    assert reason is not None
    assert "already used its plan cycle" in reason


def test_the_cap_is_checked_before_the_open_todos_rule():
    """A spent cycle must not send the model to clear todos needlessly."""
    reason = _policy(_registry()).unavailable_reason(
        ENTER_PLAN_MODE_NAME,
        _state(open_todos=True, entries=MAX_PLAN_ENTRIES_PER_TURN),
    )
    assert reason is not None
    assert "already used its plan cycle" in reason
    assert "unfinished items" not in reason


def test_the_mode_rule_is_checked_before_the_dynamic_rules():
    reason = _policy(_registry()).unavailable_reason(
        ENTER_PLAN_MODE_NAME,
        _state(mode=AgentMode.PLAN, open_todos=True, entries=1),
    )
    assert reason is not None
    assert "not available in PLAN mode" in reason


def test_a_refused_entry_is_not_capped_because_it_never_ran():
    """Only a successful entry increments the counter.  With the counter
    still at zero, a retry after clearing the todos is allowed."""
    policy = _policy(_registry())
    assert policy.unavailable_reason(
        ENTER_PLAN_MODE_NAME, _state(open_todos=True, entries=0),
    ) is not None
    assert policy.unavailable_reason(
        ENTER_PLAN_MODE_NAME, _state(open_todos=False, entries=0),
    ) is None


def test_only_enter_plan_mode_is_capped():
    policy = _policy(_registry())
    capped = _state(entries=MAX_PLAN_ENTRIES_PER_TURN)
    assert policy.unavailable_reason(PROPOSE_PLAN_NAME, capped) is not None
    assert policy.unavailable_reason("read_file", capped) is None
    # propose_plan stays available in PLAN after a denial.
    plan_state = _state(
        mode=AgentMode.PLAN, entries=MAX_PLAN_ENTRIES_PER_TURN,
    )
    assert policy.unavailable_reason(PROPOSE_PLAN_NAME, plan_state) is None


# ---------------------------------------------------------------------------
# Manager enforcement (defense in depth)
# ---------------------------------------------------------------------------


class _RecordingTool(BaseTool):
    name = "recording"
    description = "Records whether it ran."
    parameters = {"type": "object", "properties": {}}
    available_modes = frozenset({AgentMode.PLAN})

    def __init__(self) -> None:
        super().__init__()
        self.ran = False

    async def execute(self, **kwargs) -> ToolResult:
        self.ran = True
        return ToolResult(tool_name=self.name, success=True, output="ran")


@pytest.mark.asyncio
async def test_the_manager_refuses_without_running_or_checkpointing():
    tool = _RecordingTool()
    registry = create_default_registry()
    registry.register(tool)
    checkpoints: list[str] = []

    manager = ToolManager(
        registry,
        checkpoint_cb=lambda t, params: checkpoints.append(t.name) or "ckpt",
    )
    result = await manager.execute(
        ToolCall(tool_id="c1", tool_name=tool.name, parameters={}),
        state=_state(mode=AgentMode.EXECUTE),
        decision=ToolDecision(
            Permission(ActionType.WRITE, RiskLevel.MUTATING), Decision.ASK,
        ),
    )

    assert result.success is False
    assert result.tool_id == "c1"
    assert "not available" in (result.error or "")
    assert tool.ran is False
    assert checkpoints == []


@pytest.mark.asyncio
async def test_the_manager_runs_an_available_call():
    tool = _RecordingTool()
    registry = create_default_registry()
    registry.register(tool)
    manager = ToolManager(registry)

    result = await manager.execute(
        ToolCall(tool_id="c1", tool_name=tool.name, parameters={}),
        state=_state(mode=AgentMode.PLAN),
        decision=ToolDecision(
            Permission(ActionType.READ, RiskLevel.SAFE), Decision.ALLOW,
        ),
    )

    assert result.success is True
    assert tool.ran is True


# ---------------------------------------------------------------------------
# The cache invariant, end to end
# ---------------------------------------------------------------------------


class _RecordingLLM(BaseLLMProvider):
    """Scripted responses that record each request's tools and prompt."""

    def __init__(self, sequence) -> None:
        self._sequence = list(sequence)
        self._index = 0
        self.tools_history: list[list[dict]] = []
        self.system_prompts: list[str] = []

    async def generate(self, messages, tools, **kwargs):
        self.tools_history.append(tools)
        self.system_prompts.append(
            messages[0].content
            if messages and messages[0].role == "system"
            else ""
        )
        if self._index < len(self._sequence):
            response = self._sequence[self._index]
            self._index += 1
            return response
        return text_response("done")

    async def generate_compact(self, prompt, *, model):
        return "compacted"


@pytest.mark.asyncio
async def test_enter_and_approval_keep_one_tool_list_and_one_prompt(
    tmp_path,
):
    db = SQLiteDatabase(tmp_path / "availability.db")
    db.open()
    storage = StorageManager(db)
    llm = _RecordingLLM([
        tool_use_response("enter_plan_mode", {}, tool_id="enter-1"),
        tool_use_response(
            "propose_plan",
            {"title": "T", "plan_markdown": "# Plan"},
            tool_id="plan-1",
        ),
        text_response("Executing."),
    ])
    mgr = SessionManager(
        settings=Settings(
            session_dir=tmp_path, streaming_enabled=False,
        ),
        storage_manager=storage,
        llm=llm,
    )
    await mgr.resolve()

    gen = mgr.process_turn("do it")
    paused = None
    async for event in gen:
        if isinstance(event, AgentPaused):
            paused = event
            break
    assert paused is not None
    assert mgr.agent.answer_tool_call(
        paused.tool_id, [PromptAnswer(choice=0, content=None)],
    ) is True
    async for _ in gen:
        pass

    assert len(llm.tools_history) == 3
    assert len(llm.tools_history[0]) == 15
    # Byte-identical serialized tools on every request of the cycle.
    assert all(
        tools == llm.tools_history[0] for tools in llm.tools_history
    )
    # One static system prompt for the whole conversation.
    assert len(set(llm.system_prompts)) == 1

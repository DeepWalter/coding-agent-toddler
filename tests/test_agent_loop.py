"""Tests for the AgentLoop — core tool-calling orchestration.

Uses a mock LLM provider and a simple echo tool to verify the loop handles
text responses, tool calls, error recovery, permission gating, and stop
conditions.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tests.mocks import TEST_TURN_CONFIG, SlowStreamLLM
from toddler.agent.events import (
    AgentCancelled,
    AgentError,
    AgentFinished,
    AgentPaused,
    ContentDelta,
    RecoverableAgentError,
    ToolCallEnd,
    ToolCallStart,
    ToolUseStart,
)
from toddler.agent.handler import NonStreamHandler, StreamHandler
from toddler.agent.loop import AgentLoop
from toddler.config.settings import Settings
from toddler.context.manager import ContextManager
from toddler.llm import (
    LLMResponse,
    Message,
    MessageBlock,
    StreamEvent,
    TokenUsage,
)
from toddler.llm.base import BaseLLMProvider
from toddler.tools.base import (
    AgentMode,
    BaseTool,
    ToolCall,
    ToolResult,
)
from toddler.tools.builtin.question import QuestionTool
from toddler.tools.builtin.todo import TodoWriteTool
from toddler.tools.executor import CheckpointCallback, ToolExecutor
from toddler.tools.manager import ToolManager
from toddler.tools.policy import (
    FileScopePolicy,
    Permission,
    PermissionMode,
)
from toddler.tools.prompts import (
    ChoiceLevel,
    ChoiceType,
    PromptAnswer,
    PromptChoice,
    PromptChoices,
)
from toddler.tools.registry import ToolRegistry

# ============================================================================
# Mock LLM Provider
# ============================================================================


class MockLLMProvider(BaseLLMProvider):
    """A controllable LLM provider for testing the agent loop.

    Pre-load with a list of :class:`LLMResponse` objects — each call to
    :meth:`generate` consumes the next one.  When the list is exhausted
    a default "Done." text response is returned.
    """

    def __init__(self, responses: list[LLMResponse] | None = None):
        self.responses: list[LLMResponse] = responses or []
        self.call_count: int = 0
        self.messages_history: list[list[Message]] = []
        self.tools_history: list[list[dict]] = []

    async def generate(
        self,
        messages: list[Message],
        tools: list[dict],
        *,
        model: str,
        reasoning_effort: str | None = None,
        max_completion_tokens: int = 4096,
        response_format: dict | None = None,
        temperature: float = 0.0,
        stream: bool = True,
        request_title: bool = False,
    ) -> AsyncIterator[StreamEvent] | LLMResponse:
        self.messages_history.append(messages)
        self.tools_history.append(tools)
        if self.call_count < len(self.responses):
            resp = self.responses[self.call_count]
            self.call_count += 1
            return resp
        # Default: plain text end-turn.
        self.call_count += 1
        return LLMResponse(
            messages=[Message.assistant([MessageBlock.content_block("Done.")])],
            stop_reason="end_turn",
            usage=TokenUsage(input_tokens=10, output_tokens=5),
        )

    async def generate_compact(self, prompt: str, *, model: str) -> str:
        return "[compacted]"


# ============================================================================
# Helper factories
# ============================================================================


def _make_llm_response(
    text: str = "",
    tool_blocks: list[MessageBlock] | None = None,
    stop_reason: str = "end_turn",
    input_tokens: int = 10,
    output_tokens: int = 5,
) -> LLMResponse:
    """Build an :class:`LLMResponse` with minimal boilerplate."""
    blocks: list[MessageBlock] = []
    if text:
        blocks.append(MessageBlock.content_block(text))
    if tool_blocks:
        blocks.extend(tool_blocks)
    return LLMResponse(
        messages=[Message.assistant(blocks)],
        stop_reason=stop_reason,
        usage=TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens),
    )


def _make_tool_use_block(
    tool_id: str, tool_name: str, tool_input: dict | None = None
) -> MessageBlock:
    """Shortcut for creating a tool_use content block."""
    return MessageBlock.tool_use_block(tool_id, tool_name, tool_input or {})


# ============================================================================
# Simple echo tool (READ permission — no confirmation)
# ============================================================================


class EchoTool(BaseTool):
    """A read-only tool that echoes back its input."""

    name = "echo"
    description = "Echo back the message"
    parameters = {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "The message to echo"}
        },
        "required": ["message"],
    }

    async def execute(self, **kwargs) -> ToolResult:
        msg = kwargs.get("message", "")
        return ToolResult(
            tool_name="echo",
            success=True,
            output=f"Echo: {msg}",
        )

    @property
    def permission(self) -> Permission:
        return Permission.READ


class FailingTool(BaseTool):
    """A tool that always fails — for testing error recovery."""

    name = "failing"
    description = "Always fails"
    parameters = {
        "type": "object",
        "properties": {},
    }

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(
            tool_name="failing",
            success=False,
            output="",
            error="Simulated failure",
        )

    @property
    def permission(self) -> Permission:
        return Permission.READ


class WriteTool(BaseTool):
    """A mock WRITE-permission tool — triggers confirmation gating."""

    name = "write_stuff"
    description = "Write something somewhere"
    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "Content to write"}
        },
        "required": ["content"],
    }

    async def execute(self, **kwargs) -> ToolResult:
        content = kwargs.get("content", "")
        return ToolResult(
            tool_name="write_stuff",
            success=True,
            output=f"Wrote: {content}",
        )

    @property
    def permission(self) -> Permission:
        return Permission.WRITE


class FeedbackGateTool(WriteTool):
    """A WRITE gate whose rows carry all three levels."""

    name = "feedback_gate"

    def _prompt_choices(self, **kwargs) -> PromptChoices:  # noqa: ARG002
        return PromptChoices(
            type=ChoiceType.SINGLE,
            data=(
                PromptChoice("Allow", ChoiceLevel.APPROVE),
                PromptChoice("Deny", ChoiceLevel.DENY),
                PromptChoice("Why not?", ChoiceLevel.FEEDBACK),
            ),
        )


class DenyOnlyGateTool(WriteTool):
    """A gate offering no approval — the rows refuse or explain."""

    name = "deny_only_gate"

    def _prompt_choices(self, **kwargs) -> PromptChoices:  # noqa: ARG002
        return PromptChoices(
            type=ChoiceType.SINGLE,
            data=(PromptChoice("Refuse", ChoiceLevel.DENY),),
        )


class DangerousTool(BaseTool):
    """A mock SHELL_DANGEROUS-permission tool — always requires confirmation."""

    name = "dangerous_cmd"
    description = "Run a dangerous shell command"
    parameters = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "Command to run"}
        },
        "required": ["command"],
    }

    async def execute(self, **kwargs) -> ToolResult:
        cmd = kwargs.get("command", "")
        return ToolResult(
            tool_name="dangerous_cmd",
            success=True,
            output=f"Ran: {cmd}",
        )

    @property
    def permission(self) -> Permission:
        return Permission.SHELL_DANGEROUS


class RecordingTool(BaseTool):
    """A mock tool that logs its execution, with a settable tier."""

    name = "recording_tool"
    description = "Records that it ran"
    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "Content"}
        },
    }

    def __init__(self, log: list[str], tier: Permission = Permission.WRITE):
        self._log = log
        self._tier = tier

    async def execute(self, **kwargs) -> ToolResult:
        self._log.append("tool")
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"Ran: {kwargs.get('content', '')}",
        )

    @property
    def permission(self) -> Permission:
        return self._tier


# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture
def settings() -> Settings:
    """Default settings for agent loop tests."""
    return Settings()


@pytest.fixture
def registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(EchoTool())
    reg.register(FailingTool())
    reg.register(WriteTool())
    reg.register(DangerousTool())
    return reg


@pytest.fixture
def manager(registry) -> ToolManager:
    """The tool boundary the loop talks to."""
    return ToolManager(registry)


@pytest.fixture
def conv_ctx() -> ContextManager:
    """Bare ContextManager for tests (no backing session)."""
    ctx = ContextManager(MockLLMProvider(), config=TEST_TURN_CONFIG)
    ctx.load([])
    return ctx


@pytest.fixture
def loop(manager, settings, conv_ctx) -> AgentLoop:
    """AgentLoop with mock LLM, echo & failing tools, default settings."""
    return AgentLoop(
        llm_provider=MockLLMProvider(),
        tool_manager=manager,
        settings=settings,
        context=conv_ctx,
    )


# ============================================================================
# Helper — collect all events from a run
# ============================================================================


async def _collect_events(gen: AsyncIterator) -> list:
    """Drain an async generator into a list."""
    events = []
    async for event in gen:
        events.append(event)
    return events


# ============================================================================
# Tests: simple text response
# ============================================================================


class TestSimpleTextResponse:
    """Agent loop with a plain-text (end_turn) LLM response."""

    async def test_single_text_response(self, registry, manager, settings, conv_ctx):
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    text="Hello, world!",
                    stop_reason="end_turn",
                ),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Hi!", config=TEST_TURN_CONFIG))

        assert len(events) >= 2
        assert isinstance(events[0], ContentDelta)
        assert events[0].text_delta == "Hello, world!"
        assert isinstance(events[-1], AgentFinished)
        assert events[-1].reason == "LLM finished its turn."

    async def test_no_text_response(self, registry, manager, settings, conv_ctx):
        """LLM returns end_turn with no text content."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(text="", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Hi!", config=TEST_TURN_CONFIG))

        # No ContentDelta when text is empty.
        assert not any(isinstance(e, ContentDelta) for e in events)
        assert isinstance(events[-1], AgentFinished)


# ============================================================================
# Tests: tool calls
# ============================================================================


class TestToolCalls:
    """Agent loop with tool_use LLM responses."""

    async def test_single_tool_call(self, registry, manager, settings, conv_ctx):  # noqa: E501
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "call_1", "echo", {"message": "hello"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                # Second call: LLM sees tool result and finishes.
                _make_llm_response(
                    text="Got your echo!",
                    stop_reason="end_turn",
                ),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Echo please", config=TEST_TURN_CONFIG))

        # Should have: ToolCallStart, ToolCallEnd, ContentDelta, AgentFinished
        starts = [e for e in events if isinstance(e, ToolCallStart)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        texts = [e for e in events if isinstance(e, ContentDelta)]
        finishes = [e for e in events if isinstance(e, AgentFinished)]

        assert len(starts) == 1
        assert starts[0].tool_name == "echo"

        assert len(ends) == 1
        assert ends[0].result is not None
        assert ends[0].result.success
        assert "Echo: hello" in ends[0].result.output

        assert len(texts) == 1

        assert len(finishes) == 1
        assert "LLM finished" in finishes[0].reason

        # LLM should have been called twice.
        assert llm.call_count == 2

    async def test_multiple_tool_calls_in_one_response(self, registry, manager, settings, conv_ctx):
        """LLM requests multiple tools in one response."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "echo", {"message": "first"}
                        ),
                        _make_tool_use_block(
                            "c2", "echo", {"message": "second"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="All done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Double echo", config=TEST_TURN_CONFIG))

        starts = [e for e in events if isinstance(e, ToolCallStart)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]

        assert len(starts) == 2
        assert len(ends) == 2


# ============================================================================
# Tests: error recovery
# ============================================================================


class TestErrorRecovery:
    """Tool errors are fed back to the LLM as is_error=True."""

    async def test_failing_tool_error_fed_back(self, registry, manager, settings, conv_ctx):
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block("c1", "failing", {}),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="I'll try something else", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Do something", config=TEST_TURN_CONFIG))

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "Simulated failure" in ends[0].result.error

        # Verify the LLM received the error in its second call.
        assert llm.call_count == 2
        second_call_msgs = llm.messages_history[1]
        tool_msgs = [m for m in second_call_msgs if m.role == "tool"]
        assert len(tool_msgs) == 1
        tool_block = tool_msgs[0].blocks[0]
        assert tool_block.is_error is True
        assert "Simulated failure" in tool_block.tool_result_content

    async def test_unknown_tool_error(self, registry, manager, settings, conv_ctx):
        """Calling a tool not in the registry should produce an error result."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block("c1", "nonexistent", {}),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Ok, I'll adapt", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Try unknown tool", config=TEST_TURN_CONFIG))

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "Unknown tool" in ends[0].result.error

    async def test_llm_call_error(self, registry, manager, settings, conv_ctx):
        """When the LLM call itself raises, RecoverableAgentError + AgentFinished are yielded."""

        class FailingLLM(MockLLMProvider):
            async def generate(
                self, messages, tools, *, model, reasoning_effort=None,
                max_completion_tokens=4096, response_format=None,
                temperature=0.0, stream=True, request_title=False,
            ):
                raise RuntimeError("API connection lost")

        loop = AgentLoop(FailingLLM(), manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Hi", config=TEST_TURN_CONFIG))

        errors = [e for e in events if isinstance(e, AgentError)]
        finishes = [e for e in events if isinstance(e, AgentFinished)]

        assert len(errors) == 1
        assert "API connection lost" in errors[0].message
        assert isinstance(errors[0], RecoverableAgentError)
        assert len(finishes) == 1


# ============================================================================
# Tests: permission gating
# ============================================================================


class TestPermissionGating:
    """AgentPaused is yielded when a WRITE tool needs confirmation."""

    async def test_write_tool_yields_agent_paused(self, registry, manager, settings, conv_ctx):
        """A WRITE tool should always pause the loop for confirmation."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "write_stuff", {"content": "important data"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Written!", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)

        gen = loop.run("Write this down", config=TEST_TURN_CONFIG)
        events: list = []

        # Manually step through to handle the async confirmation.
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                # External code approves
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 1
        # The mock declares no description param and names no path, so the
        # card falls back to the summary — a call still names itself.
        assert "write_stuff" in paused[0].prompt.description
        assert paused[0].prompt.choices.type is ChoiceType.SINGLE
        assert [
            row.level for row in paused[0].prompt.choices.data
        ] == [
            ChoiceLevel.APPROVE,
            ChoiceLevel.DENY,
            ChoiceLevel.FEEDBACK,
        ]

        # Tool should have executed after approval.
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert ends[0].result.success
        assert "Wrote:" in ends[0].result.output

    async def test_cancel_write_tool_ends_the_turn(
        self, registry, manager, settings, conv_ctx,
    ):
        """Cancelling a pause ends the turn with a cancelled result.

        Cancelling is not denying: the user withdrew the question
        itself, so the model must not get the result fed back within the
        turn.  It waits for the next user input instead.
        """
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "write_stuff", {"content": "nope"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Ok, I won't write", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)

        gen = loop.run("Write this", config=TEST_TURN_CONFIG)
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(event.tool_id, None)

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "cancelled" in ends[0].result.error.lower()

        cancelled = [e for e in events if isinstance(e, AgentCancelled)]
        assert len(cancelled) == 1
        assert cancelled[0].tool_id == "c1"
        assert not [e for e in events if isinstance(e, AgentFinished)]
        # The turn ended at the pause — the model never got a second call.
        assert llm.call_count == 1

    async def test_read_tool_auto_approves(self, registry, manager, settings, conv_ctx):
        """READ tools should not trigger AgentPaused."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "echo", {"message": "test"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Echo test", config=TEST_TURN_CONFIG))

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 0  # READ auto-approves


class TestPermissionMode:
    """AgentLoop respects the PermissionMode on its own state."""

    async def test_write_tool_auto_approves_in_auto_mode(
        self, registry, manager, settings, conv_ctx,
    ):
        """In AUTO mode, WRITE tools should NOT pause for confirmation."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "write_stuff", {"content": "auto-approved"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )
        loop.set_permission_mode(PermissionMode.AUTO)

        gen = loop.run("Write this", config=TEST_TURN_CONFIG)
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 0  # WRITE auto-approved in AUTO mode

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert ends[0].result.success

    async def test_dangerous_tool_still_pauses_in_auto_mode(
        self, registry, manager, settings, conv_ctx,
    ):
        """In AUTO mode, SHELL_DANGEROUS tools still pause."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "dangerous_cmd", {"command": "rm -rf /"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )
        loop.set_permission_mode(PermissionMode.AUTO)

        gen = loop.run(
            "Delete everything", config=TEST_TURN_CONFIG,
        )
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 1
        assert "dangerous_cmd" in paused[0].prompt.description

    async def test_write_tool_pauses_in_manual_mode(
        self, registry, manager, settings, conv_ctx,
    ):
        """In MANUAL mode, WRITE tools should pause (current behavior)."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "write_stuff", {"content": "needs confirm"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )

        gen = loop.run("Write this", config=TEST_TURN_CONFIG)
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 1  # WRITE still pauses in MANUAL mode

    async def test_explicit_manual_mode_pauses_for_write(
        self, registry, manager, settings, conv_ctx,
    ):
        """When MANUAL mode is explicitly set, WRITE tools pause."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "write_stuff", {"content": "default"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings, context=conv_ctx,
        )
        loop.set_permission_mode(PermissionMode.MANUAL)

        gen = loop.run("Write this", config=TEST_TURN_CONFIG)
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 1  # WRITE pauses (MANUAL default)


class AutoApproveGateTool(WriteTool):
    """A WRITE gate offering the run-automatic approval.

    Applies the injected gating mode itself — the contract for a tool
    declaring ``handles_permission_choice``.
    """

    name = "auto_gate"
    should_fail = False
    handles_permission_choice = True

    def __init__(self) -> None:
        super().__init__()
        self.seen_permission_mode: PermissionMode | None = None

    def _prompt_choices(self, **kwargs) -> PromptChoices:  # noqa: ARG002
        return PromptChoices(
            type=ChoiceType.SINGLE,
            data=(
                PromptChoice("Approve", ChoiceLevel.APPROVE),
                PromptChoice(
                    "Approve and run automatic",
                    ChoiceLevel.APPROVE_AUTO,
                ),
                PromptChoice("Deny", ChoiceLevel.DENY),
            ),
        )

    async def execute(self, **kwargs) -> ToolResult:
        self.seen_permission_mode = kwargs.get("permission_mode")
        if self.should_fail:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="Simulated failure",
            )
        state = kwargs.get("agent_state")
        if state is not None and self.seen_permission_mode is not None:
            state.update(permission_mode=self.seen_permission_mode)
        return await super().execute(**kwargs)


class TestApproveAndRunAutomatic:
    """The AUTO row is resolved by the loop and applied by the tool."""

    @staticmethod
    def _loop(tool, responses, settings, conv_ctx) -> AgentLoop:
        registry = ToolRegistry()
        registry.register(tool)
        return AgentLoop(
            MockLLMProvider(responses=responses),
            ToolManager(registry),
            settings,
            context=conv_ctx,
        )

    @staticmethod
    def _responses() -> list:
        return [
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "c1", "auto_gate", {"content": "x"},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ]

    @staticmethod
    async def _run(loop) -> list:
        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=1)],
                ) is True
        return events

    async def test_a_successful_call_switches_gating_to_auto(
        self, settings, conv_ctx,
    ):
        tool = AutoApproveGateTool()
        loop = self._loop(tool, self._responses(), settings, conv_ctx)

        events = await self._run(loop)

        assert tool.seen_permission_mode is PermissionMode.AUTO
        assert loop.permission_mode is PermissionMode.AUTO
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert ends[0].result.success

    async def test_a_plain_approve_injects_no_permission_mode(
        self, settings, conv_ctx,
    ):
        tool = AutoApproveGateTool()
        loop = self._loop(tool, self._responses(), settings, conv_ctx)

        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                ) is True

        assert tool.seen_permission_mode is None
        assert loop.permission_mode is PermissionMode.MANUAL
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1 and ends[0].result.success

    async def test_a_failed_call_leaves_gating_alone(
        self, settings, conv_ctx,
    ):
        tool = AutoApproveGateTool()
        tool.should_fail = True
        loop = self._loop(tool, self._responses(), settings, conv_ctx)

        events = await self._run(loop)

        # The loop resolved the row and injected the mode; the tool
        # applies it only on success, so the failure leaves state alone.
        assert tool.seen_permission_mode is PermissionMode.AUTO
        assert loop.permission_mode is PermissionMode.MANUAL
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success


class PathTool(BaseTool):
    """A mock READ tool whose reach is the file it names."""

    name = "read_path"
    description = "Read the named file"
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": "File to read"}
        },
        "required": ["file_path"],
    }
    path_params = ("file_path",)

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"Read: {kwargs.get('file_path')}",
        )

    @property
    def permission(self) -> Permission:
        return Permission.READ


class TestFileScopeGating:
    """Where a call reaches counts as much as what it does.

    A restricted file is refused without a prompt — it is policy, not a
    question — and a file outside the workspace is never taken on the
    agent's own judgement, in either mode.
    """

    @pytest.fixture
    def workspace(self, tmp_path: Path) -> Path:
        (tmp_path / ".env").write_text("API_KEY=secret\n")
        (tmp_path / "notes.txt").write_text("notes\n")
        return tmp_path

    @pytest.fixture
    def make_loop(self, settings, conv_ctx):
        """Build a loop over a registry whose tool carries *workspace*'s
        policy — the wiring :class:`SessionManager` does."""

        def build(workspace: Path, responses, mode=PermissionMode.MANUAL):
            policy = FileScopePolicy(workspace, (".env",))
            registry = ToolRegistry()
            registry.register(PathTool())
            loop = AgentLoop(
                MockLLMProvider(responses=responses),
                ToolManager(registry, scope_policy=policy),
                settings,
                context=conv_ctx,
            )
            loop.set_permission_mode(mode)
            return loop

        return build

    @staticmethod
    def _responses(file_path: str) -> list:
        return [
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block("c1", "read_path", {"file_path": file_path})
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ]

    @pytest.mark.parametrize("mode", [PermissionMode.MANUAL, PermissionMode.AUTO])
    async def test_a_restricted_file_is_denied_without_asking(
        self, make_loop, workspace, mode
    ):
        """No pause: there is nothing to ask.  A restricted path is
        refused whatever the mode, so approving is not an option the user
        is offered."""
        loop = make_loop(
            workspace, self._responses(str(workspace / ".env")), mode,
        )
        events = await _collect_events(
            loop.run("Read .env", config=TEST_TURN_CONFIG),
        )

        assert not [e for e in events if isinstance(e, AgentPaused)]

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "restricted" in ends[0].result.error
        assert ".env" in ends[0].result.error

    @pytest.mark.parametrize("mode", [PermissionMode.MANUAL, PermissionMode.AUTO])
    async def test_an_external_file_pauses(self, make_loop, workspace, mode):
        """Outside the workspace is the user's call — in AUTO too, where
        the agent is otherwise trusted to run on its own."""
        loop = make_loop(
            workspace, self._responses("/etc/hosts"), mode,
        )

        gen = loop.run(
            "Read /etc/hosts", config=TEST_TURN_CONFIG,
        )
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert len(paused) == 1
        # A call that names a file is about that file: the card says which
        # one, by the path the call used rather than the tool's name.
        assert paused[0].prompt.description == "/etc/hosts"

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert ends[0].result.success  # approved, so it ran

    async def test_a_workspace_file_runs_unasked(self, make_loop, workspace):
        """The fast path: nothing changed for a call inside the workspace."""
        loop = make_loop(
            workspace, self._responses(str(workspace / "notes.txt")),
        )
        events = await _collect_events(
            loop.run("Read notes", config=TEST_TURN_CONFIG),
        )

        assert not [e for e in events if isinstance(e, AgentPaused)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert ends[0].result.success


class TestExecutorCheckpoint:
    """The executor takes the checkpoint its caller asked for.

    It reads no tier of its own: *mutating* is the caller's answer, and
    that answer alone orders the checkpoint — taken before the call runs,
    so the write it records is the write it can undo.
    """

    @staticmethod
    def _executor(
        log: list[str], cb: CheckpointCallback | None
    ) -> ToolExecutor:
        registry = ToolRegistry()
        registry.register(RecordingTool(log))
        return ToolExecutor(registry, checkpoint_cb=cb)

    @staticmethod
    def _call() -> ToolCall:
        return ToolCall(
            tool_id="c1",
            tool_name="recording_tool",
            parameters={"content": "hi"},
        )

    async def test_a_mutating_call_is_checkpointed_before_it_runs(self):
        log: list[str] = []

        def checkpoint(tool, params):   # noqa: ARG001
            log.append("checkpoint")
            return "ck1"

        executor = self._executor(log, checkpoint)

        result = await executor.execute(self._call(), mutating=True)

        assert log == ["checkpoint", "tool"]
        assert result.success
        assert result.checkpoint_id == "ck1"

    async def test_a_read_only_call_is_not_checkpointed(self):
        log: list[str] = []

        def checkpoint(tool, params):   # noqa: ARG001
            log.append("checkpoint")
            return "ck1"

        executor = self._executor(log, checkpoint)

        result = await executor.execute(self._call(), mutating=False)

        assert log == ["tool"]
        assert result.success
        assert result.checkpoint_id is None

    async def test_without_a_callback_the_call_still_runs(self):
        """A session with no checkpoint manager is not a broken session."""
        log: list[str] = []
        executor = self._executor(log, None)

        result = await executor.execute(self._call(), mutating=True)

        assert log == ["tool"]
        assert result.success
        assert result.checkpoint_id is None


class TestCheckpointOnWrite:
    """What the gate read is what orders the checkpoint.

    The loop classifies the call once and hands the answer down, so an
    approved write is snapshotted before it runs and a read never is —
    the hand-off the executor's own cases cannot see.
    """

    @staticmethod
    def _loop(log, tier, responses, settings, conv_ctx) -> AgentLoop:
        def checkpoint(tool, params):   # noqa: ARG001
            log.append("checkpoint")
            return "ck1"

        registry = ToolRegistry()
        registry.register(RecordingTool(log, tier=tier))
        manager = ToolManager(registry, checkpoint_cb=checkpoint)
        return AgentLoop(
            MockLLMProvider(responses=responses),
            manager,
            settings,
            context=conv_ctx,
        )

    @staticmethod
    def _responses() -> list:
        return [
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "c1", "recording_tool", {"content": "hi"}
                    )
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ]

    async def test_an_approved_write_is_checkpointed(
        self, settings, conv_ctx
    ):
        """MANUAL asks about a write; approving it still snapshots first."""
        log: list[str] = []
        loop = self._loop(
            log, Permission.WRITE, self._responses(), settings, conv_ctx
        )

        gen = loop.run("Write it", config=TEST_TURN_CONFIG)
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert log == ["checkpoint", "tool"]
        assert ends[0].result.checkpoint_id == "ck1"

    async def test_a_read_is_not_checkpointed(self, settings, conv_ctx):
        log: list[str] = []
        loop = self._loop(
            log, Permission.READ, self._responses(), settings, conv_ctx
        )

        events = await _collect_events(
            loop.run("Read it", config=TEST_TURN_CONFIG)
        )

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert log == ["tool"]
        assert ends[0].result.checkpoint_id is None


class TestApprovalChannel:
    """The pause and the answer are one channel, open for exactly as long
    as the call it paused is waiting on it — no longer (a spent answer
    must not become the next call's) and no shorter (a front-end answers
    on a task of its own, after the loop has resumed and is waiting)."""

    def _loop(self, registry, manager, settings, conv_ctx, responses):
        return AgentLoop(
            MockLLMProvider(responses=responses),
            manager,
            settings,
            context=conv_ctx,
        )

    @staticmethod
    def _write_response(content: str, tool_id: str = "c1"):
        return _make_llm_response(
            tool_blocks=[
                _make_tool_use_block(tool_id, "write_stuff", {"content": content})
            ],
            stop_reason="tool_use",
        )

    async def test_an_answer_arriving_after_the_loop_resumed_lands(
        self, registry, manager, settings, conv_ctx
    ):
        """The browser answers from its socket task, so the loop has
        resumed and is waiting on the channel before the click lands —
        the shape the CLI never shows, since it asks the user from inside
        the consumer loop and resumes only afterwards."""
        loop = self._loop(registry, manager, settings, conv_ctx, [
            self._write_response("from the browser"),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        paused = asyncio.Event()
        events: list = []

        async def drain() -> None:
            async for event in loop.run("Write this", config=TEST_TURN_CONFIG):
                events.append(event)
                if isinstance(event, AgentPaused):
                    paused.set()

        task = asyncio.create_task(drain())
        await asyncio.wait_for(paused.wait(), timeout=5)
        # Let the generator resume and reach its wait, as the runner does
        # the moment it has broadcast the pause.
        await asyncio.sleep(0.05)
        loop.answer_tool_call("c1", [PromptAnswer(choice=0)])
        await asyncio.wait_for(task, timeout=5)

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert ends[0].result.success

    async def test_a_late_answer_does_not_answer_the_next_call(
        self, registry, manager, settings, conv_ctx
    ):
        """Two gated calls in one turn: approving the first must leave the
        second still a question.  A channel that stayed answered — or an
        answer read off the next call's channel — would run it unasked."""
        loop = self._loop(registry, manager, settings, conv_ctx, [
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block("c1", "write_stuff", {"content": "one"}),
                    _make_tool_use_block("c2", "write_stuff", {"content": "two"}),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])

        pauses = 0
        events: list = []
        async for event in loop.run("Write twice", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                pauses += 1
                if pauses == 1:
                    loop.answer_tool_call(
                        event.tool_id, [PromptAnswer(choice=0)],
                    )
                else:
                    # Deny the second: the first ran, so the turn goes on
                    # and the model sees both results.
                    loop.answer_tool_call(
                        event.tool_id, [PromptAnswer(choice=1)],
                    )

        assert pauses == 2      # the second call was asked about on its own
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert [e.result.success for e in ends] == [True, False]
        assert "denied" in ends[1].result.error.lower()

    async def test_answering_nothing_is_a_no_op(self, loop):
        """Both front-ends answer optimistically, and an answer with no
        pause to land on must land nowhere — not on whatever is paused by
        the time it arrives."""
        assert loop.answer_tool_call("", [PromptAnswer(choice=0)]) is False
        assert loop.answer_tool_call("", None) is False
        assert loop._tools._pause is None

    async def test_a_leftover_pause_does_not_survive_a_new_run(self, loop):
        """A pause from a run that ended unspent must not be answerable
        once the next run starts."""
        loop._tools.prepare_call(
            ToolCall(
                tool_id="old",
                tool_name="write_stuff",
                parameters={"content": "x"},
            ),
            loop.state,
        )
        assert loop._tools._pause is not None

        await _collect_events(loop.run("Hi", config=TEST_TURN_CONFIG))

        assert loop._tools._pause is None
        assert loop.answer_tool_call(
            "old", [PromptAnswer(choice=0)],
        ) is False


# ============================================================================
# Tests: stop conditions
# ============================================================================


class TestStopConditions:
    """AgentLoop respects max_iterations."""

    async def test_max_iterations_stops_loop(self, registry, manager, settings, conv_ctx):
        """When the LLM keeps requesting tools, max_iterations caps it."""
        # Each response requests a tool, so the loop will keep going.
        tool_response = _make_llm_response(
            tool_blocks=[
                _make_tool_use_block("c1", "echo", {"message": "looping"}),
            ],
            stop_reason="tool_use",
        )

        llm = MockLLMProvider(responses=[tool_response] * 10)
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(
            loop.run("Loop forever", config=TEST_TURN_CONFIG, max_iterations=3)
        )

        finishes = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finishes) == 1
        assert "max_iterations" in finishes[0].reason.lower() or \
            "maximum iterations" in finishes[0].reason.lower()

    async def test_tool_use_with_empty_calls_stops(self, registry, manager, settings, conv_ctx):
        """LLM says tool_use but provides no tool blocks — should stop."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[],  # empty
                    stop_reason="tool_use",
                ),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Do something", config=TEST_TURN_CONFIG))

        finishes = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finishes) == 1
        assert "no tool calls" in finishes[0].reason.lower()

    async def test_an_unknown_stop_reason_finishes_with_its_message(
        self, registry, manager, settings, conv_ctx,
    ):
        """Every non-tool_use reason is classified above; there is no
        separate unexpected-reason path left in the loop."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(text="Hmm", stop_reason="content_filter"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(
            loop.run("Do something", config=TEST_TURN_CONFIG),
        )

        finishes = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finishes) == 1
        assert "content_filter" in finishes[0].reason
        assert "unexpectedly" in finishes[0].reason


# ============================================================================
# Tests: conversation context
# ============================================================================


class TestContextManager:
    """The LLM receives the full conversation history."""

    async def test_tool_results_appear_in_next_call(self, registry, manager, settings, conv_ctx):
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1", "echo", {"message": "ctx test"}
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Complete", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        await _collect_events(loop.run("Test context", config=TEST_TURN_CONFIG))

        # Second call should include: system, user, assistant (tool_use), tool
        second_msgs = llm.messages_history[1]
        roles = [m.role for m in second_msgs]
        assert "system" in roles
        assert "user" in roles
        assert "assistant" in roles
        assert "tool" in roles

    async def test_mark_turn_cancelled_answers_dangling_tool_use(self, conv_ctx):
        """A cancel mid-approval leaves orphaned assistant tool_use blocks —
        the repair answers each with a cancelled tool_result (keeping the
        assistant message intact) and appends a marker."""
        await conv_ctx.prepare_turn("refactor thing")
        conv_ctx.append(Message.assistant([
            MessageBlock.content_block("I'll check the files."),
            MessageBlock.tool_use_block("t1", "read_file", {"path": "x.py"}),
            MessageBlock.tool_use_block("t2", "grep", {"pattern": "foo"}),
        ]))

        repaired = conv_ctx.mark_turn_cancelled()

        # The answered tool_use blocks come back so the live stream can
        # report the same results the transcript replays.
        assert [(b.tool_id, b.tool_name) for b in repaired] == [
            ("t1", "read_file"), ("t2", "grep"),
        ]
        assert [b.tool_input for b in repaired] == [
            {"path": "x.py"}, {"pattern": "foo"},
        ]

        msgs = conv_ctx.messages
        assert [m.role for m in msgs] == [
            "system", "user", "assistant", "tool", "user",
        ]
        # The assistant message is untouched — text and tool_use survive.
        assert [b.type for b in msgs[2].blocks] == [
            "content", "tool_use", "tool_use",
        ]
        # One tool_result per dangling call, paired by tool_id, marked
        # as an error so the model knows the call never ran.
        assert [b.type for b in msgs[3].blocks] == ["tool_result", "tool_result"]
        assert [b.tool_id for b in msgs[3].blocks] == ["t1", "t2"]
        assert all(b.is_error for b in msgs[3].blocks)
        assert all("cancelled" in b.tool_result_content for b in msgs[3].blocks)
        assert msgs[-1].content == "[The previous turn was cancelled by the user.]"

    async def test_mark_turn_cancelled_skips_calls_that_already_answered(
        self, conv_ctx,
    ):
        """A cancel can land after some calls of one assistant message ran:
        only the calls with no result yet are answered, so a finished call
        is never recorded as cancelled."""
        await conv_ctx.prepare_turn("refactor thing")
        conv_ctx.append(Message.assistant([
            MessageBlock.tool_use_block("t1", "read_file", {"path": "x.py"}),
            MessageBlock.tool_use_block("t2", "read_file", {"path": "y.py"}),
            MessageBlock.tool_use_block("t3", "grep", {"pattern": "foo"}),
        ]))
        # The first call ran before the cancel; its result is persisted.
        conv_ctx.append(Message.tool([
            MessageBlock.tool_result_block("t1", "x.py contents"),
        ]))

        repaired = conv_ctx.mark_turn_cancelled()

        assert [b.tool_id for b in repaired] == ["t2", "t3"]
        msgs = conv_ctx.messages
        assert [m.role for m in msgs] == [
            "system", "user", "assistant", "tool", "tool", "user",
        ]
        # The first result is untouched; the repair answers only the rest.
        assert msgs[3].blocks[0].tool_result_content == "x.py contents"
        assert [b.tool_id for b in msgs[4].blocks] == ["t2", "t3"]
        assert all(b.is_error for b in msgs[4].blocks)

    async def test_mark_turn_cancelled_answers_nothing_after_a_full_batch(
        self, conv_ctx,
    ):
        """Every call answered means nothing is dangling, even though the
        tool-calling assistant message is still the last one there."""
        await conv_ctx.prepare_turn("refactor thing")
        conv_ctx.append(Message.assistant([
            MessageBlock.tool_use_block("t1", "read_file", {"path": "x.py"}),
        ]))
        conv_ctx.append(Message.tool([
            MessageBlock.tool_result_block("t1", "x.py contents"),
        ]))

        repaired = conv_ctx.mark_turn_cancelled()

        assert repaired == []
        assert [m.role for m in conv_ctx.messages] == [
            "system", "user", "assistant", "tool", "user",
        ]

    async def test_mark_turn_cancelled_keeps_complete_messages(self, conv_ctx):
        """A cancel mid-stream keeps the partial history — the next turn
        continues from it; only the marker is added."""
        await conv_ctx.prepare_turn("write a test")
        conv_ctx.append(Message.assistant([
            MessageBlock.content_block("Sure — I'll start by looking at"),
        ]))

        repaired = conv_ctx.mark_turn_cancelled()

        # Nothing was dangling, so there is nothing to report live.
        assert repaired == []

        msgs = conv_ctx.messages
        assert [m.role for m in msgs] == ["system", "user", "assistant", "user"]
        assert msgs[-1].content == "[The previous turn was cancelled by the user.]"

    async def test_system_prompt_is_built_by_context(self, registry, manager, settings, conv_ctx):  # noqa: E501
        """The system prompt is assembled by ContextManager.prepare_turn()."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(text="Ok", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        await _collect_events(loop.run("Hi", config=TEST_TURN_CONFIG))

        first_msgs = llm.messages_history[0]
        sys_msg = first_msgs[0]
        assert sys_msg.role == "system"
        # Should contain base persona (not empty).
        assert "Toddler" in sys_msg.content


# ============================================================================
# Tests: partial output preserved on cancel
# ============================================================================


class TestHandlerPartialContent:
    """``get_partial_content()`` exposes the model's output so far — the
    loop appends it to the context when a turn is cancelled mid-stream."""

    async def test_stream_handler_partial_text_mid_stream(self):
        """A snapshot taken between chunks keeps the text so far."""

        async def stream() -> AsyncIterator[StreamEvent]:
            yield StreamEvent(type="content_delta", data={"text_delta": "Hello "})
            yield StreamEvent(type="content_delta", data={"text_delta": "world"})

        handler = StreamHandler()
        gen = handler.process(stream())
        assert isinstance(await gen.__anext__(), ContentDelta)

        partial = handler.get_partial_content()
        assert [b.type for b in partial] == ["content"]
        assert partial[0].text == "Hello "

    async def test_stream_handler_partial_includes_started_tool_call(self):
        """A tool call started before the cancel is kept, its accumulated
        arguments parsed once at snapshot time."""

        async def stream() -> AsyncIterator[StreamEvent]:
            yield StreamEvent(type="content_delta", data={"text_delta": "Checking"})
            yield StreamEvent(
                type="tool_use_start",
                data={"tool_id": "t1", "tool_name": "read_file"},
            )
            yield StreamEvent(
                type="tool_use_delta",
                data={
                    "tool_id": "t1",
                    "input_delta": {"arguments_fragment": '{"path": "x.py"}'},
                },
            )

        handler = StreamHandler()
        events = [e async for e in handler.process(stream())]

        # The fragment yields no event of its own: it is accumulated.
        assert [type(e) for e in events] == [ContentDelta, ToolUseStart]

        partial = handler.get_partial_content()
        assert [b.type for b in partial] == ["content", "tool_use"]
        assert partial[1].tool_id == "t1"
        assert partial[1].tool_name == "read_file"
        assert partial[1].tool_input == {"path": "x.py"}

    async def test_a_cancel_snapshot_of_a_truncated_call_parses_to_nothing(self):
        """Arguments cut off mid-JSON must snapshot without raising — the
        repair path keeps the dangling call, with no input to name."""

        async def stream() -> AsyncIterator[StreamEvent]:
            yield StreamEvent(
                type="tool_use_start",
                data={"tool_id": "t1", "tool_name": "read_file"},
            )
            yield StreamEvent(
                type="tool_use_delta",
                data={
                    "tool_id": "t1",
                    "input_delta": {"arguments_fragment": '{"path": "x'},
                },
            )

        handler = StreamHandler()
        _ = [e async for e in handler.process(stream())]

        partial = handler.get_partial_content()
        assert [b.type for b in partial] == ["tool_use"]
        assert partial[0].tool_input == {}

    async def test_a_scalar_argument_snapshots_to_nothing(self):
        """A model that streams a bare JSON scalar must not blow up the
        block assembly: only an object is a tool input."""

        async def stream() -> AsyncIterator[StreamEvent]:
            yield StreamEvent(
                type="tool_use_start",
                data={"tool_id": "t1", "tool_name": "read_file"},
            )
            yield StreamEvent(
                type="tool_use_delta",
                data={
                    "tool_id": "t1",
                    "input_delta": {"arguments_fragment": "42"},
                },
            )

        handler = StreamHandler()
        _ = [e async for e in handler.process(stream())]

        partial = handler.get_partial_content()
        assert partial[0].tool_input == {}

    async def test_non_stream_handler_partial_content(self):
        """The complete response is available as soon as processing
        starts."""
        handler = NonStreamHandler()
        gen = handler.process(_make_llm_response(text="Complete answer"))
        assert isinstance(await gen.__anext__(), ContentDelta)

        partial = handler.get_partial_content()
        assert [b.type for b in partial] == ["content"]
        assert partial[0].text == "Complete answer"

    async def test_partial_content_empty_before_stream(self):
        """Nothing produced yet — no partial content to preserve."""
        assert StreamHandler().get_partial_content() == []
        assert NonStreamHandler().get_partial_content() == []


class TestCancelMidStream:
    """A cancel while the LLM is streaming text preserves the partial
    output in the context — the next turn can continue from it."""

    async def test_partial_text_kept_in_context(
        self, registry, manager, settings, conv_ctx,
    ):
        llm = SlowStreamLLM("Partial response that never finishes")
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )

        events = []

        async def _collect() -> None:
            async for event in loop.run("explain", config=TEST_TURN_CONFIG, stream=True):
                events.append(event)

        task = asyncio.create_task(_collect())
        for _ in range(200):
            if any(isinstance(e, ContentDelta) for e in events):
                break
            await asyncio.sleep(0.01)
        assert any(isinstance(e, ContentDelta) for e in events), (
            "the first text delta never streamed"
        )

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # The partial output landed in the context, cut off mid-stream.
        assistant_msgs = [
            m for m in conv_ctx.messages if m.role == "assistant"
        ]
        assert len(assistant_msgs) == 1
        assert "Partial" in assistant_msgs[0].content
        assert "never finishes" not in assistant_msgs[0].content

        # The usual cancel repair follows the partial text with the marker.
        conv_ctx.mark_turn_cancelled()
        msgs = conv_ctx.messages
        assert msgs[-2].role == "assistant"
        assert msgs[-1].role == "user"
        assert msgs[-1].content == "[The previous turn was cancelled by the user.]"


# ============================================================================
# Tests: multiple iterations
# ============================================================================


class TestMultiIteration:
    """The loop correctly chains multiple LLM → tool → LLM rounds."""

    async def test_three_rounds(self, registry, manager, settings, conv_ctx):
        """Three rounds of tool calls before finishing."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block("r1", "echo", {"message": "a"}),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block("r2", "echo", {"message": "b"}),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Final answer", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events = await _collect_events(loop.run("Multi-round", config=TEST_TURN_CONFIG))

        starts = [e for e in events if isinstance(e, ToolCallStart)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        texts = [e for e in events if isinstance(e, ContentDelta)]

        assert len(starts) == 2  # two rounds of tool calls
        assert len(ends) == 2
        assert len(texts) == 1  # final text response
        assert llm.call_count == 3


# ============================================================================
# Tests: call description
# ============================================================================


class TestCallDescription:
    """The required call-description param rides through the whole loop."""

    async def test_prompt_shows_it_and_the_call_still_runs(
        self, registry, manager, settings, conv_ctx
    ):
        """``WriteTool`` declares nothing of its own, so the param the
        model wrote is what the card shows, with no per-tool wiring.  It
        also has to survive into the tool-call event the transcript is
        built from."""
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block(
                            "c1",
                            "write_stuff",
                            {
                                "content": "important data",
                                "description": "record the deploy token",
                            },
                        ),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="Written!", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(llm, manager, settings, context=conv_ctx)
        events: list = []

        async for event in loop.run("Write this down", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        paused = [e for e in events if isinstance(e, AgentPaused)]
        assert paused[0].prompt.description == "record the deploy token"

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert ends[0].result.success
        assert ends[0].input["description"] == "record the deploy token"


# ============================================================================
# Tests: ask_user questions
# ============================================================================


def _question_payload() -> list[dict]:
    return [
        {
            "title": "Storage",
            "content": "Where should sessions live?",
            "choices": [
                {"title": "SQLite", "content": "One file, no server."},
                {"title": "Redis", "content": "Shared storage."},
            ],
        },
    ]


class TestUserQuestions:
    """A tool with the ``INTERACT`` tier pauses the loop for an answer."""

    @pytest.fixture
    def question_registry(self) -> ToolRegistry:
        reg = ToolRegistry()
        reg.register(QuestionTool())
        return reg

    @pytest.fixture
    def question_manager(self, question_registry) -> ToolManager:
        return ToolManager(question_registry)

    def _loop(self, llm, manager, settings, conv_ctx):
        return AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )

    async def test_answers_are_returned_as_the_tool_result(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": _question_payload()},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        events = []
        async for event in loop.run("Ask", config=TEST_TURN_CONFIG):
            events.append(event)
            if (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                # An out-of-range index is not an answer; a valid one is.
                assert loop.answer_tool_call(
                    "q1", [PromptAnswer(choice=99)],
                ) is False
                assert loop.answer_tool_call(
                    "q1", [PromptAnswer(choice=1)],
                ) is True

        asked = [e for e in events if isinstance(e, AgentPaused)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]

        assert len(asked) == 1
        assert asked[0].prompt.choices.type is ChoiceType.QUESTION
        assert asked[0].prompt.choices.data[0].title == "Storage"
        assert asked[0].tool_id == "q1"
        assert len(ends) == 1
        assert ends[0].result.success
        assert "Redis" in ends[0].result.output
        assert ends[0].result.metadata["answers"] == [
            {"choice": 1, "content": None},
        ]

        # The next model call sees the answer as this call's tool result.
        tool_messages = [
            message for message in llm.messages_history[-1]
            if message.role == "tool"
        ]
        assert "Redis" in tool_messages[-1].blocks[-1].tool_result_content

    async def test_an_other_answer_carries_the_users_text(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": _question_payload()},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        other_index = -1
        ends = []
        async for event in loop.run("Ask", config=TEST_TURN_CONFIG):
            if (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                other_index = len(event.prompt.choices.data[0].choices) - 1
                # A blank Other is not an answer; typed words settle it.
                assert loop.answer_tool_call(
                    "q1", [PromptAnswer(choice=other_index)],
                ) is False
                assert loop.answer_tool_call(
                    "q1",
                    [PromptAnswer(choice=other_index, content="DuckDB")],
                ) is True
            if isinstance(event, ToolCallEnd):
                ends.append(event)

        assert len(ends) == 1
        assert ends[0].result.success
        assert "DuckDB" in ends[0].result.output
        assert ends[0].result.metadata["answers"] == [
            {"choice": other_index, "content": "DuckDB"},
        ]

    async def test_auto_mode_still_pauses_for_an_answer(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        """The pause is input, not a risk decision: AUTO must not skip it."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": _question_payload()},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = AgentLoop(
            llm, question_manager, settings,
            context=conv_ctx,
        )
        loop.set_permission_mode(PermissionMode.AUTO)

        pauses = []
        ends = []
        async for event in loop.run(
            "Ask", config=TEST_TURN_CONFIG,
        ):
            if (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                pauses.append(event)
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                ) is True
            if isinstance(event, ToolCallEnd):
                ends.append(event)

        assert len(pauses) == 1
        assert len(ends) == 1
        assert ends[0].result.success

    async def test_invalid_arguments_do_not_pause(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": []},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        events = await _collect_events(
            loop.run("Ask", config=TEST_TURN_CONFIG),
        )

        assert not [e for e in events if isinstance(e, AgentPaused)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "Invalid ask_user call" in ends[0].result.error

    async def test_stale_and_malformed_answers_are_rejected(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": _question_payload()},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        async for event in loop.run("Ask", config=TEST_TURN_CONFIG):
            if not (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                continue
            assert loop.answer_tool_call(
                "other", [PromptAnswer(choice=0)],
            ) is False
            assert loop.answer_tool_call("q1", []) is False
            assert loop.answer_tool_call(
                "q1", [PromptAnswer(choice=5)],
            ) is False
            assert loop.answer_tool_call(
                "q1", [PromptAnswer(choice=True)],
            ) is False
            assert loop.answer_tool_call(
                "q1", [PromptAnswer(choice=0)],
            ) is True
            # One-shot: the settled channel takes no second answer.
            assert loop.answer_tool_call(
                "q1", [PromptAnswer(choice=1)],
            ) is False

    async def test_cancelling_the_questions_ends_the_turn(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        """A cancelled question set is the user deciding not to answer —
        the turn ends there, so the model cannot guess in-turn."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": _question_payload()},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        events = []
        async for event in loop.run("Ask", config=TEST_TURN_CONFIG):
            events.append(event)
            if (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                assert loop.answer_tool_call("q1", None) is True
                assert loop.answer_tool_call("q1", None) is False

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "cancelled" in ends[0].result.error.lower()
        # The cancelled result keeps the questions as its durable record
        # even though the tool never ran.
        assert ends[0].result.metadata["declined"] is True
        assert [
            question["title"]
            for question in ends[0].result.metadata["questions"]
        ] == ["Storage"]

        cancelled = [e for e in events if isinstance(e, AgentCancelled)]
        assert len(cancelled) == 1
        assert cancelled[0].tool_name == "ask_user"
        assert not [e for e in events if isinstance(e, AgentFinished)]
        # The model never got a second call.
        assert llm.call_count == 1

    async def test_two_asks_in_one_response_pause_twice(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        payload = _question_payload()
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": payload},
                    ),
                    _make_tool_use_block(
                        "q2", "ask_user", {"questions": payload},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        asked: list[str] = []
        async for event in loop.run("Ask", config=TEST_TURN_CONFIG):
            if (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                asked.append(event.tool_id)
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )

        assert asked == ["q1", "q2"]

    async def test_closing_the_generator_clears_the_channel(
        self, question_registry, question_manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "q1", "ask_user", {"questions": _question_payload()},
                    ),
                ],
                stop_reason="tool_use",
            ),
        ])
        loop = self._loop(
            llm, question_manager, settings, conv_ctx,
        )

        gen = loop.run("Ask", config=TEST_TURN_CONFIG)
        async for event in gen:
            if (
                isinstance(event, AgentPaused)
                and event.prompt.choices.type is ChoiceType.QUESTION
            ):
                assert loop._tools._pause is not None
                break
        await gen.aclose()
        assert loop._tools._pause is None

    async def test_nothing_pending_is_rejected(self, loop):
        assert loop.answer_tool_call(
            "q1", [PromptAnswer(choice=0)],
        ) is False
        assert loop.answer_tool_call("q1", None) is False


class TestChoiceLevels:
    """The row's level — not its title — decides the answer."""

    @pytest.fixture
    def level_registry(self) -> ToolRegistry:
        reg = ToolRegistry()
        reg.register(FeedbackGateTool())
        reg.register(DenyOnlyGateTool())
        return reg

    @pytest.fixture
    def level_manager(self, level_registry) -> ToolManager:
        return ToolManager(level_registry)

    async def test_feedback_refuses_the_call_and_continues(
        self, level_registry, level_manager, settings, conv_ctx,
    ):
        """Feedback is a redirect, not a deny: the call does not run, its
        words reach the model, and the turn keeps going."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "f1", "feedback_gate", {"content": "x"},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = AgentLoop(
            llm, level_manager, settings,
            context=conv_ctx,
        )

        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                assert event.prompt.choices.type is ChoiceType.SINGLE
                assert loop.answer_tool_call(
                    event.tool_id,
                    [PromptAnswer(
                        choice=2, content="use the other file",
                    )],
                ) is True

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "use the other file" in ends[0].result.error
        # The call never ran — its only success output would say "Wrote:".
        assert ends[0].result.output == ""

        # The turn continued: the model was called again and finished.
        assert llm.call_count == 2
        finished = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert not finished[0].stopped

    async def test_approve_is_refused_without_an_approve_row(
        self, level_registry, level_manager, settings, conv_ctx,
    ):
        """A deny-only gate denies one call, which is the whole message —
        so the turn ends with the denial result waiting for the user."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "d1", "deny_only_gate", {"content": "x"},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = AgentLoop(
            llm, level_manager, settings,
            context=conv_ctx,
        )

        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                # Index 1 names no row; the only row (0) is a DENY.
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=1)],
                ) is False
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                ) is True

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "denied" in ends[0].result.error.lower()

        finished = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert finished[0].stopped
        assert llm.call_count == 1
        assert not [e for e in events if isinstance(e, AgentCancelled)]


class TestTurnStopping:
    """Deny and cancel rules across a whole assistant message."""

    @pytest.fixture
    def stop_registry(self) -> ToolRegistry:
        reg = ToolRegistry()
        reg.register(FeedbackGateTool())
        reg.register(DenyOnlyGateTool())
        return reg

    @pytest.fixture
    def stop_manager(self, stop_registry) -> ToolManager:
        return ToolManager(stop_registry)

    def _loop(self, llm, manager, settings, conv_ctx):
        return AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )

    @staticmethod
    def _tool_message(conv_ctx) -> Message:
        tools = [m for m in conv_ctx.messages if m.role == "tool"]
        assert len(tools) == 1
        return tools[0]

    async def test_every_call_denied_ends_the_turn(
        self, stop_registry, stop_manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block("d1", "deny_only_gate", {"content": "a"}),
                    _make_tool_use_block("d2", "deny_only_gate", {"content": "b"}),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, stop_manager, settings, conv_ctx,
        )

        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                ) is True

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 2          # both were asked, not short-circuited
        assert not any(end.result.success for end in ends)

        finished = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert finished[0].stopped
        assert llm.call_count == 1

        # Every tool_call_id is answered, so the next request is valid.
        blocks = self._tool_message(conv_ctx).blocks
        assert [b.tool_id for b in blocks] == ["d1", "d2"]
        assert all(b.is_error for b in blocks)

    async def test_one_approved_call_keeps_the_turn_alive(
        self, stop_registry, stop_manager, settings, conv_ctx,
    ):
        """Deny does not short-circuit: an approval elsewhere in the
        message means the turn continues with both results."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block("d1", "deny_only_gate", {"content": "a"}),
                    _make_tool_use_block("f1", "feedback_gate", {"content": "b"}),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, stop_manager, settings, conv_ctx,
        )

        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if isinstance(event, AgentPaused):
                if event.tool_id == "d1":
                    loop.answer_tool_call(
                        event.tool_id, [PromptAnswer(choice=0)],
                    )
                else:
                    loop.answer_tool_call(
                        event.tool_id, [PromptAnswer(choice=0)],
                    )

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert [end.result.success for end in ends] == [False, True]

        finished = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert not finished[0].stopped
        assert llm.call_count == 2

    async def test_cancel_mid_batch_skips_the_rest(
        self, stop_registry, stop_manager, settings, conv_ctx,
    ):
        """Approving one call and cancelling the next ends the turn at
        the cancel; the untouched calls are answered, never asked."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block("f1", "feedback_gate", {"content": "a"}),
                    _make_tool_use_block("f2", "feedback_gate", {"content": "b"}),
                    _make_tool_use_block("d3", "deny_only_gate", {"content": "c"}),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, stop_manager, settings, conv_ctx,
        )

        pauses = 0
        events = []
        async for event in loop.run("Write", config=TEST_TURN_CONFIG):
            events.append(event)
            if not isinstance(event, AgentPaused):
                continue
            pauses += 1
            if pauses == 1:
                loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                )
            else:
                loop.answer_tool_call(event.tool_id, None)

        # The third call was never asked about.
        assert pauses == 2
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert [end.result.success for end in ends] == [True, False, False]
        assert "cancelled" in ends[1].result.error.lower()
        assert "not executed" in ends[2].result.error.lower()
        assert "cancelled" in ends[2].result.error.lower()

        cancelled = [e for e in events if isinstance(e, AgentCancelled)]
        assert len(cancelled) == 1
        assert cancelled[0].tool_id == "f2"
        assert not [e for e in events if isinstance(e, AgentFinished)]
        assert llm.call_count == 1

        blocks = self._tool_message(conv_ctx).blocks
        assert [b.tool_id for b in blocks] == ["f1", "f2", "d3"]
        assert blocks[0].is_error is False
        assert blocks[1].is_error and blocks[2].is_error

    async def test_turn_cancel_mid_batch_keeps_finished_results(
        self, stop_registry, stop_manager, settings, conv_ctx,
    ):
        """A turn cancelled mid-batch keeps the results that already
        landed; the cancel repair then answers only the calls that did
        not, so nothing that ran is rewritten as cancelled."""
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block("c1", "feedback_gate", {"content": "a"}),
                    _make_tool_use_block("c2", "feedback_gate", {"content": "b"}),
                    _make_tool_use_block("c3", "feedback_gate", {"content": "c"}),
                ],
                stop_reason="tool_use",
            ),
        ])
        loop = self._loop(
            llm, stop_manager, settings, conv_ctx,
        )

        gen = loop.run("Write", config=TEST_TURN_CONFIG)
        pauses = 0
        async for event in gen:
            if not isinstance(event, AgentPaused):
                continue
            pauses += 1
            if pauses == 1:
                assert loop.answer_tool_call(
                    event.tool_id, [PromptAnswer(choice=0)],
                ) is True
            else:
                break
        # The turn is cancelled while the second call waits: the loop is
        # closed mid-batch instead of finishing it.
        await gen.aclose()

        # The call that ran is on the record; the paused one and the
        # untouched one are not.
        tools = [m for m in conv_ctx.messages if m.role == "tool"]
        assert len(tools) == 1
        assert [b.tool_id for b in tools[0].blocks] == ["c1"]
        assert tools[0].blocks[0].is_error is False

        # The session's cancel repair fills in exactly the missing calls.
        repaired = conv_ctx.mark_turn_cancelled()
        assert [b.tool_id for b in repaired] == ["c2", "c3"]

        tools = [m for m in conv_ctx.messages if m.role == "tool"]
        assert [b.tool_id for m in tools for b in m.blocks] == [
            "c1", "c2", "c3",
        ]
        assert [b.is_error for m in tools for b in m.blocks] == [
            False, True, True,
        ]

    async def test_policy_denial_does_not_end_the_turn(
        self, settings, conv_ctx, tmp_path,
    ):
        """A blocked restricted call is the policy speaking, not the
        user — it never counts toward an all-denied stop."""
        (tmp_path / ".env").write_text("API_KEY=secret\n")
        policy = FileScopePolicy(tmp_path, (".env",))
        registry = ToolRegistry()
        registry.register(PathTool())
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "p1", "read_path",
                        {"file_path": str(tmp_path / ".env")},
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done", stop_reason="end_turn"),
        ])
        loop = self._loop(
            llm, ToolManager(registry, scope_policy=policy), settings, conv_ctx,
        )

        events = await _collect_events(
            loop.run("Read .env", config=TEST_TURN_CONFIG),
        )

        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "restricted" in (ends[0].result.error or "")
        # The refusal is an ordinary failed result: the turn went on to
        # the next model call instead of stopping.
        assert llm.call_count == 2
        finished = [e for e in events if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert not finished[0].stopped


class TestDynamicToolSchemas:
    """The tool list is rebuilt for every request, not once per run."""

    async def test_tool_registered_mid_turn_reaches_next_request(
        self, registry, manager, settings, conv_ctx,
    ):
        class LateTool(BaseTool):
            name = "late_tool"
            description = "Registered while the turn is running"
            parameters = {"type": "object", "properties": {}}

            async def execute(self, **kwargs) -> ToolResult:
                return ToolResult(
                    tool_name="late_tool",
                    success=True,
                    output="late",
                )

        class RegisteringTool(BaseTool):
            name = "register_late_tool"
            description = "Registers LateTool"
            parameters = {"type": "object", "properties": {}}

            async def execute(self, **kwargs) -> ToolResult:
                if manager.get("late_tool") is None:
                    manager.register(LateTool())
                return ToolResult(
                    tool_name="register_late_tool",
                    success=True,
                    output="registered",
                )

        manager.register(RegisteringTool())
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[
                        _make_tool_use_block("c1", "register_late_tool"),
                    ],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )
        await _collect_events(
            loop.run("register please", config=TEST_TURN_CONFIG),
        )

        first = {t["function"]["name"] for t in llm.tools_history[0]}
        second = {t["function"]["name"] for t in llm.tools_history[1]}
        assert "late_tool" not in first
        assert "late_tool" in second


class TestRequestReminder:
    """The loop asks the context for a decorated request copy.

    The reminder text comes from the live ``AgentState``; the unit
    tests for appending live with the context manager
    (``tests/test_context_request.py``).
    """

    async def test_the_loop_sends_the_reminder_but_stores_none(
        self, registry, settings, conv_ctx,
    ):
        registry.register(TodoWriteTool())
        manager = ToolManager(registry)
        llm = MockLLMProvider(responses=[
            _make_llm_response(
                tool_blocks=[
                    _make_tool_use_block(
                        "t1", "todo_write",
                        {
                            "todos": [
                                {
                                    "content": "Do the thing",
                                    "status": "pending",
                                },
                            ],
                        },
                    ),
                ],
                stop_reason="tool_use",
            ),
            _make_llm_response(text="Done."),
        ])
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )
        await _collect_events(loop.run(
            "hello", config=TEST_TURN_CONFIG,
        ))

        # The request after the todo_write carries the reminder; the
        # buffer itself never holds one.
        sent = llm.messages_history[1][-1]
        reminder = sent.content + "".join(
            block.tool_result_content or ""
            for block in sent.blocks
            if block.type == "tool_result"
        )
        assert "Current mode: EXECUTE. Todo list:" in reminder
        assert "- [ ] Do the thing" in reminder
        for message in conv_ctx.messages:
            assert (
                "Current mode: EXECUTE. Todo list:" not in message.content
            )

    async def test_a_fresh_loop_uses_execute(
        self, registry, manager, settings, conv_ctx,
    ):
        llm = MockLLMProvider()
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )
        await _collect_events(loop.run("hello", config=TEST_TURN_CONFIG))

        # A fresh EXECUTE state has no todos, so the request is bare.
        sent = llm.messages_history[0][-1]
        assert sent.content == "hello"


class _TrackingWriteTool(BaseTool):
    """A WRITE tool that records whether it ran.

    Under MANUAL gating a WRITE call would pause; the availability check
    must refuse it before the gate ever opens a card.
    """

    name = "tracking"
    description = "Records whether it ran."
    parameters = {"type": "object", "properties": {}}

    def __init__(self) -> None:
        super().__init__()
        self.ran = False

    @property
    def permission(self) -> Permission:
        return Permission.WRITE

    async def execute(self, **kwargs) -> ToolResult:
        self.ran = True
        return ToolResult(tool_name=self.name, success=True, output="ran")


class _PlanOnlyWriteTool(_TrackingWriteTool):
    """A WRITE tool declared PLAN-only — refused in an EXECUTE turn."""

    name = "tracking"
    available_modes = frozenset({AgentMode.PLAN})


class TestAvailabilityPreGate:
    """An unavailable call is refused before the permission gate."""

    async def test_refused_without_a_pause_or_execution(
        self, settings, conv_ctx,
    ):
        tool = _PlanOnlyWriteTool()
        registry = ToolRegistry()
        registry.register(tool)
        manager = ToolManager(registry)
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[_make_tool_use_block("c1", "tracking")],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )

        # The default state is EXECUTE, so the PLAN-only tool is refused.
        events = await _collect_events(
            loop.run("do it", config=TEST_TURN_CONFIG),
        )

        assert not any(isinstance(e, AgentPaused) for e in events)
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert ends[0].result is not None
        assert ends[0].result.success is False
        assert "not available in EXECUTE mode" in (
            ends[0].result.error or ""
        )
        assert tool.ran is False
        # The refusal continues the turn — the model gets a second call.
        assert len(llm.tools_history) == 2

    async def test_an_available_call_still_reaches_the_gate(
        self, settings, conv_ctx,
    ):
        tool = _PlanOnlyWriteTool()
        registry = ToolRegistry()
        registry.register(tool)
        manager = ToolManager(registry)
        llm = MockLLMProvider(
            responses=[
                _make_llm_response(
                    tool_blocks=[_make_tool_use_block("c1", "tracking")],
                    stop_reason="tool_use",
                ),
                _make_llm_response(text="done", stop_reason="end_turn"),
            ]
        )
        loop = AgentLoop(
            llm, manager, settings,
            context=conv_ctx,
        )

        loop.enter_plan()
        gen = loop.run("do it", config=TEST_TURN_CONFIG)
        paused = None
        async for event in gen:
            if isinstance(event, AgentPaused):
                paused = event
                break
        assert paused is not None
        assert loop.answer_tool_call(
            paused.tool_id, [PromptAnswer(choice=0, content=None)],
        ) is True
        remaining = await _collect_events(gen)
        assert remaining  # the run completed after the answer
        assert tool.ran is True


def test_persona_points_at_ask_user():
    from toddler.context.builder import _BASE_PERSONA

    assert "ask_user" in _BASE_PERSONA


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

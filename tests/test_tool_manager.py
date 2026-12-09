"""Tests for ToolManager — the tool boundary the loop talks to."""

from __future__ import annotations

import pytest

from toddler.agent.state import AgentState
from toddler.agent.tool_manager import (
    CallEffect,
    ToolDecision,
    ToolManager,
)
from toddler.tools import create_default_registry
from toddler.tools.base import (
    AgentMode,
    BaseTool,
    ToolCall,
    ToolResult,
)
from toddler.tools.plan import PROPOSE_PLAN_NAME, PlanValidationError
from toddler.tools.policy import (
    Decision,
    FileScope,
    Permission,
    PermissionMode,
)
from toddler.tools.prompts import (
    AnswerVerdict,
    PromptAnswer,
    Question,
    QuestionChoice,
)


class _EchoTool(BaseTool):
    """A READ tool that echoes its arguments and records its runs."""

    name = "echo"
    description = "Echo back the message"
    parameters = {
        "type": "object",
        "properties": {"message": {"type": "string"}},
    }

    def __init__(self) -> None:
        super().__init__()
        self.ran = False
        self.seen: dict = {}

    async def execute(self, **kwargs) -> ToolResult:
        self.ran = True
        self.seen = kwargs
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"Echo: {kwargs.get('message', '')}",
        )

    @property
    def permission(self) -> Permission:
        return Permission.READ


class _WriteTool(_EchoTool):
    name = "write_stuff"

    @property
    def permission(self) -> Permission:
        return Permission.WRITE


class _UnclassifiableTool(_EchoTool):
    name = "unclassifiable"

    def get_permission(self, **kwargs) -> Permission:
        raise ValueError(f"cannot classify {kwargs!r}")


class _RestrictedTool(_EchoTool):
    name = "restricted"

    def get_file_scope(self, **kwargs) -> FileScope:
        return FileScope.RESTRICTED


class _PlanOnlyTool(_EchoTool):
    name = "plan_only"
    available_modes = frozenset({AgentMode.PLAN})


def _state(*, mode: AgentMode = AgentMode.EXECUTE) -> AgentState:
    return AgentState(mode=mode)


def _call(name: str, tool_id: str = "c1") -> ToolCall:
    return ToolCall(tool_id=tool_id, tool_name=name, parameters={})


def _registry(*tools: BaseTool):
    registry = create_default_registry()
    for tool in tools:
        registry.register(tool)
    return registry


# ---------------------------------------------------------------------------
# Registry surface
# ---------------------------------------------------------------------------


def test_schemas_match_the_registry():
    registry = create_default_registry()
    manager = ToolManager(registry)
    assert manager.to_api_schemas() == registry.to_api_schemas()


def test_get_resolves_and_answers_none_for_unknown():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    assert manager.get("echo") is tool
    assert manager.get("no_such_tool") is None


def test_register_reaches_the_next_schema_list():
    manager = ToolManager(_registry())
    tool = _EchoTool()
    manager.register(tool)

    assert manager.get("echo") is tool
    names = [
        schema["function"]["name"] for schema in manager.to_api_schemas()
    ]
    assert "echo" in names


# ---------------------------------------------------------------------------
# Availability
# ---------------------------------------------------------------------------


def test_availability_delegates_an_allowed_call():
    manager = ToolManager(_registry())
    assert manager.unavailable_reason("read_file", _state()) is None


def test_availability_delegates_a_refused_call():
    manager = ToolManager(_registry())
    reason = manager.unavailable_reason(PROPOSE_PLAN_NAME, _state())
    assert reason is not None
    assert "not available in EXECUTE mode" in reason


def test_availability_leaves_an_unknown_tool_to_the_executor():
    manager = ToolManager(_registry())
    assert manager.unavailable_reason("no_such_tool", _state()) is None


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------


def test_an_unknown_tool_is_allowed_for_the_executor_to_answer():
    decision = ToolManager(_registry()).decision_for(
        _call("no_such_tool"), _state(),
    )
    assert decision.permission is None
    assert decision.decision is Decision.ALLOW
    # No tier read: checkpoint as mutating rather than skip the snapshot.
    assert decision.mutating is True


def test_a_read_is_allowed_under_manual_gating():
    decision = ToolManager(_registry(_EchoTool())).decision_for(
        _call("echo"), _state(),
    )
    assert decision.permission is Permission.READ
    assert decision.decision is Decision.ALLOW
    assert decision.mutating is False


def test_a_write_asks_under_manual_gating():
    decision = ToolManager(_registry(_WriteTool())).decision_for(
        _call("write_stuff"), _state(),
    )
    assert decision.permission is Permission.WRITE
    assert decision.decision is Decision.ASK
    assert decision.mutating is True


def test_a_write_is_allowed_under_auto_gating():
    state = AgentState(
        mode=AgentMode.EXECUTE,
        permission_mode=PermissionMode.AUTO,
    )
    decision = ToolManager(_registry(_WriteTool())).decision_for(
        _call("write_stuff"), state,
    )
    assert decision.decision is Decision.ALLOW


def test_a_restricted_scope_is_denied():
    decision = ToolManager(_registry(_RestrictedTool())).decision_for(
        _call("restricted"), _state(),
    )
    assert decision.decision is Decision.DENY


def test_a_classification_failure_asks_and_counts_as_mutating():
    decision = ToolManager(_registry(_UnclassifiableTool())).decision_for(
        _call("unclassifiable"), _state(),
    )
    assert decision.permission is None
    assert decision.decision is Decision.ASK
    assert decision.mutating is True


def test_the_mode_comes_from_the_states_permission_mode():
    manager = ToolManager(_registry(_WriteTool()))
    state = _state()
    assert manager.decision_for(
        _call("write_stuff"), state,
    ).decision is Decision.ASK

    state.permission_mode = PermissionMode.AUTO
    assert manager.decision_for(
        _call("write_stuff"), state,
    ).decision is Decision.ALLOW


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def test_the_tools_prompt_comes_back():
    prompt = ToolManager(_registry()).build_call_prompt(
        ToolCall(
            tool_id="c1",
            tool_name=PROPOSE_PLAN_NAME,
            parameters={"title": "T", "plan_markdown": "# Plan"},
        ),
    )
    assert prompt.title == "Approve this plan?"
    assert prompt.content == "# Plan"


def test_invalid_arguments_raise():
    with pytest.raises(PlanValidationError):
        ToolManager(_registry()).build_call_prompt(
            ToolCall(
                tool_id="c1",
                tool_name=PROPOSE_PLAN_NAME,
                parameters={"title": "", "plan_markdown": ""},
            ),
        )


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_available_call_runs_and_carries_the_call_id():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    decision = ToolDecision(Permission.READ, Decision.ALLOW)
    result = await manager.execute(
        ToolCall(
            tool_id="c9", tool_name="echo", parameters={"message": "hi"},
        ),
        state=_state(),
        decision=decision,
    )

    assert result.success
    assert result.tool_id == "c9"
    assert "Echo: hi" in result.output
    assert tool.ran is True


@pytest.mark.asyncio
async def test_extra_params_are_injected():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    result = await manager.execute(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.READ, Decision.ALLOW),
        extra_params={"injected": "value"},
    )

    assert result.success
    assert tool.seen["injected"] == "value"


@pytest.mark.asyncio
async def test_every_call_receives_the_live_turn_state():
    """The manager injects the same mutable object the loop holds, so a
    control tool's change is visible to the next call."""
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    state = _state()

    await manager.execute(
        _call("echo"),
        state=state,
        decision=ToolDecision(Permission.READ, Decision.ALLOW),
    )

    assert tool.seen["agent_state"] is state


@pytest.mark.asyncio
async def test_an_unavailable_call_does_not_run_or_checkpoint():
    tool = _PlanOnlyTool()
    checkpoints: list[str] = []
    manager = ToolManager(
        _registry(tool),
        checkpoint_cb=lambda t, params: checkpoints.append(t.name) or "ck",
    )
    result = await manager.execute(
        _call("plan_only"),
        state=_state(mode=AgentMode.EXECUTE),
        decision=ToolDecision(Permission.WRITE, Decision.ASK),
    )

    assert result.success is False
    assert "not available in EXECUTE mode" in (result.error or "")
    assert tool.ran is False
    assert checkpoints == []


@pytest.mark.asyncio
async def test_a_mutating_decision_orders_the_checkpoint():
    checkpoints: list[str] = []
    manager = ToolManager(
        _registry(_WriteTool()),
        checkpoint_cb=lambda t, params: checkpoints.append(t.name) or "ck1",
    )
    result = await manager.execute(
        _call("write_stuff"),
        state=_state(),
        decision=ToolDecision(Permission.WRITE, Decision.ASK),
    )

    assert result.success
    assert checkpoints == ["write_stuff"]
    assert result.checkpoint_id == "ck1"


@pytest.mark.asyncio
async def test_a_non_mutating_decision_skips_the_checkpoint():
    checkpoints: list[str] = []
    manager = ToolManager(
        _registry(_EchoTool()),
        checkpoint_cb=lambda t, params: checkpoints.append(t.name) or "ck1",
    )
    result = await manager.execute(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.READ, Decision.ALLOW),
    )

    assert result.success
    assert checkpoints == []
    assert result.checkpoint_id is None


@pytest.mark.asyncio
async def test_an_unknown_tool_gets_the_executors_error():
    manager = ToolManager(_registry())
    result = await manager.execute(
        _call("no_such_tool"),
        state=_state(),
        decision=ToolDecision(None, Decision.ALLOW),
    )

    assert result.success is False
    assert "Unknown tool" in (result.error or "")


# ---------------------------------------------------------------------------
# Gated execution — the decision and the settled answer, in one place
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gated_allow_runs_the_call():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.READ, Decision.ALLOW),
    )

    assert result.success
    assert effect is CallEffect.CONTINUE
    assert tool.ran is True


@pytest.mark.asyncio
async def test_gated_deny_answers_blocked_without_running():
    tool = _RestrictedTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("restricted"),
        state=_state(),
        decision=ToolDecision(Permission.READ, Decision.DENY),
    )

    assert result.success is False
    assert "Blocked" in (result.error or "")
    assert effect is CallEffect.CONTINUE
    assert tool.ran is False


@pytest.mark.asyncio
async def test_gated_unknown_tool_gets_the_executors_error():
    result, effect = await ToolManager(_registry()).execute_gated(
        _call("no_such_tool"),
        state=_state(),
        decision=ToolDecision(None, Decision.ALLOW),
    )

    assert result.success is False
    assert "Unknown tool" in (result.error or "")
    assert effect is CallEffect.CONTINUE


@pytest.mark.asyncio
async def test_a_granted_question_pause_runs_with_the_payload():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    question = Question(
        title="T",
        content="C",
        choices=(QuestionChoice("A", "a"),),
    )

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.INTERACT, Decision.ASK),
        verdict=AnswerVerdict.GRANTED,
        answers=[PromptAnswer(choice=0)],
        questions=(question,),
    )

    assert result.success
    assert effect is CallEffect.CONTINUE
    assert tool.seen["answers"] == [PromptAnswer(choice=0)]
    assert tool.seen["parsed_questions"] == (question,)


@pytest.mark.asyncio
async def test_a_granted_auto_row_injects_the_permission_mode():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.WRITE, Decision.ASK),
        verdict=AnswerVerdict.GRANTED,
        answers=[PromptAnswer(choice=1)],
        permission_mode=PermissionMode.AUTO,
    )

    assert result.success
    assert effect is CallEffect.CONTINUE
    assert tool.seen["permission_mode"] is PermissionMode.AUTO


@pytest.mark.asyncio
async def test_no_permission_mode_is_injected_without_the_auto_row():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.WRITE, Decision.ASK),
        verdict=AnswerVerdict.GRANTED,
        answers=[PromptAnswer(choice=0)],
    )

    assert result.success
    assert effect is CallEffect.CONTINUE
    assert "permission_mode" not in tool.seen


@pytest.mark.asyncio
async def test_feedback_refuses_with_the_users_words_and_continues():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.INTERACT, Decision.ASK),
        verdict=AnswerVerdict.FEEDBACK,
        answers=[PromptAnswer(choice=0, content="use the other file")],
    )

    assert result.success is False
    assert "use the other file" in (result.error or "")
    assert effect is CallEffect.CONTINUE
    assert tool.ran is False


@pytest.mark.asyncio
async def test_a_denied_answer_denies_the_call():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.INTERACT, Decision.ASK),
        verdict=AnswerVerdict.DENIED,
        answers=[PromptAnswer(choice=0)],
    )

    assert result.success is False
    assert "denied" in (result.error or "").lower()
    assert effect is CallEffect.DENIED
    assert tool.ran is False


@pytest.mark.asyncio
async def test_a_declined_pause_cancels_the_turn():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.INTERACT, Decision.ASK),
        declined=True,
    )

    assert result.success is False
    assert "cancelled" in (result.error or "").lower()
    assert effect is CallEffect.CANCELLED
    assert tool.ran is False


@pytest.mark.asyncio
async def test_a_declined_question_pause_keeps_the_questions():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    question = Question(
        title="T",
        content="C",
        choices=(QuestionChoice("A", "a"),),
    )

    result, effect = await manager.execute_gated(
        _call("echo"),
        state=_state(),
        decision=ToolDecision(Permission.INTERACT, Decision.ASK),
        questions=(question,),
        declined=True,
    )

    assert effect is CallEffect.CANCELLED
    assert result.metadata["declined"] is True
    assert result.metadata["questions"] == [question.to_dict()]
    assert tool.ran is False

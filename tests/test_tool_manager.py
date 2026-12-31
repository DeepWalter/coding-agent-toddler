"""Tests for ToolManager — the tool boundary the loop talks to."""

from __future__ import annotations

import asyncio

import pytest

from toddler.agent.state import AgentState
from toddler.tools import create_default_registry
from toddler.tools.base import (
    AgentMode,
    BaseTool,
    ToolCall,
    ToolResult,
)
from toddler.tools.builtin.plan import PROPOSE_PLAN_NAME, PlanValidationError
from toddler.tools.manager import (
    CallEffect,
    DirectCall,
    ImmediateCall,
    PausedCall,
    ToolDecision,
    ToolManager,
)
from toddler.tools.policy import (
    ActionType,
    Decision,
    FileScopePolicy,
    Permission,
    PermissionMode,
    RiskLevel,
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

    permission = Permission(ActionType.READ, RiskLevel.SAFE)


class _WriteTool(_EchoTool):
    name = "write_stuff"

    permission = Permission(ActionType.WRITE, RiskLevel.MUTATING)


class _UnclassifiableTool(_EchoTool):
    name = "unclassifiable"

    def analyze_call(self, **kwargs):
        raise ValueError(f"cannot classify {kwargs!r}")


class _RestrictedTool(_EchoTool):
    name = "restricted"
    parameters = {
        "type": "object",
        "properties": {"file_path": {"type": "string"}},
    }
    path_params = ("file_path",)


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
    # No permission read: checkpoint as mutating rather than skip the
    # snapshot.
    assert decision.mutating is True


def test_a_read_is_allowed_under_manual_gating():
    decision = ToolManager(_registry(_EchoTool())).decision_for(
        _call("echo"), _state(),
    )
    assert decision.permission == Permission(ActionType.READ, RiskLevel.SAFE)
    assert decision.decision is Decision.ALLOW
    assert decision.mutating is False


def test_a_write_asks_under_manual_gating():
    decision = ToolManager(_registry(_WriteTool())).decision_for(
        _call("write_stuff"), _state(),
    )
    assert decision.permission == Permission(ActionType.WRITE, RiskLevel.MUTATING)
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


def _write_call(path) -> ToolCall:
    return ToolCall(
        tool_id="c1",
        tool_name="write_file",
        parameters={"file_path": str(path), "content": "x"},
    )


def _file_manager(workspace, restricted=()):
    return ToolManager(
        create_default_registry(),
        scope_policy=FileScopePolicy(workspace, restricted),
    )


def test_creating_a_new_file_is_allowed_under_manual_gating(tmp_path):
    decision = _file_manager(tmp_path).decision_for(
        _write_call(tmp_path / "new.txt"), _state(),
    )
    assert decision.permission == Permission(
        ActionType.WRITE, RiskLevel.SAFE,
    )
    assert decision.decision is Decision.ALLOW
    # A new file replaces nothing, so there is nothing to checkpoint.
    assert decision.mutating is False


def test_overwriting_an_existing_file_asks_under_manual_gating(tmp_path):
    existing = tmp_path / "old.txt"
    existing.write_text("old\n", encoding="utf-8")
    decision = _file_manager(tmp_path).decision_for(
        _write_call(existing), _state(),
    )
    assert decision.permission == Permission(
        ActionType.WRITE, RiskLevel.MUTATING,
    )
    assert decision.decision is Decision.ASK


def test_creating_a_new_file_outside_the_workspace_still_asks(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    decision = _file_manager(workspace).decision_for(
        _write_call(tmp_path / "outside.txt"), _state(),
    )
    assert decision.decision is Decision.ASK


def test_creating_a_new_restricted_file_is_denied(tmp_path):
    decision = _file_manager(tmp_path, (".env",)).decision_for(
        _write_call(tmp_path / ".env"), _state(),
    )
    assert decision.decision is Decision.DENY


def test_a_restricted_scope_is_denied(tmp_path):
    policy = FileScopePolicy(tmp_path, (".env",))
    manager = ToolManager(_registry(_RestrictedTool()), scope_policy=policy)
    decision = manager.decision_for(
        ToolCall(
            tool_id="c1",
            tool_name="restricted",
            parameters={"file_path": str(tmp_path / ".env")},
        ),
        _state(),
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
# Call lifecycle — prepare, answer, finish
# ---------------------------------------------------------------------------


def test_an_unavailable_call_is_prepared_finished():
    manager = ToolManager(_registry(_PlanOnlyTool()))

    prepared = manager.prepare_call(
        _call("plan_only"), _state(mode=AgentMode.EXECUTE),
    )

    assert isinstance(prepared, ImmediateCall)
    assert prepared.result.success is False
    assert "not available in EXECUTE mode" in (prepared.result.error or "")
    assert prepared.effect is CallEffect.CONTINUE
    # No channel opened: there is nothing to answer.
    assert manager.answer_call("c1", [PromptAnswer(choice=0)]) is False


def test_invalid_arguments_become_a_correctable_error():
    manager = ToolManager(_registry())

    prepared = manager.prepare_call(
        ToolCall(
            tool_id="p1",
            tool_name=PROPOSE_PLAN_NAME,
            parameters={"title": "", "plan_markdown": ""},
        ),
        _state(mode=AgentMode.PLAN),
    )

    assert isinstance(prepared, ImmediateCall)
    assert "Invalid propose_plan call" in (prepared.result.error or "")
    assert prepared.effect is CallEffect.CONTINUE
    assert manager.answer_call("p1", [PromptAnswer(choice=0)]) is False


def test_a_call_needing_no_approval_prepares_direct():
    manager = ToolManager(_registry(_EchoTool()))

    prepared = manager.prepare_call(_call("echo"), _state())

    assert isinstance(prepared, DirectCall)
    assert manager.answer_call("", [PromptAnswer(choice=0)]) is False


def test_a_gated_call_opens_the_answer_channel():
    manager = ToolManager(_registry(_WriteTool()))

    prepared = manager.prepare_call(_call("write_stuff"), _state())

    assert isinstance(prepared, PausedCall)
    assert prepared.prompt.choices is not None
    # The channel opens before the prompt can reach a front-end.
    assert manager.answer_call("", [PromptAnswer(choice=0)]) is True


def test_a_stale_answer_leaves_the_pause_open():
    manager = ToolManager(_registry(_WriteTool()))
    manager.prepare_call(_call("write_stuff"), _state())

    assert manager.answer_call(
        "other", [PromptAnswer(choice=0)],
    ) is False
    assert manager.answer_call("", [PromptAnswer(choice=0)]) is True


def test_an_invalid_or_duplicate_answer_lands_nowhere():
    manager = ToolManager(_registry(_WriteTool()))
    manager.prepare_call(_call("write_stuff"), _state())

    assert manager.answer_call("c1", [PromptAnswer(choice=99)]) is False
    assert manager.answer_call("c1", [PromptAnswer(choice=0)]) is True
    assert manager.answer_call("c1", [PromptAnswer(choice=0)]) is False


def test_abandoning_a_pause_closes_the_channel():
    manager = ToolManager(_registry(_WriteTool()))
    prepared = manager.prepare_call(_call("write_stuff"), _state())

    manager.abandon_call(prepared)

    assert manager.answer_call("c1", [PromptAnswer(choice=0)]) is False


def test_clearing_drops_a_leftover_pause():
    manager = ToolManager(_registry(_WriteTool()))
    manager.prepare_call(_call("write_stuff"), _state())

    manager.clear_pause()

    assert manager.answer_call("c1", [PromptAnswer(choice=0)]) is False


@pytest.mark.asyncio
async def test_a_direct_call_finishes_by_running():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    state = _state()

    prepared = manager.prepare_call(
        ToolCall("c1", "echo", {"message": "hi"}), state,
    )
    result, effect = await manager.finish_call(prepared, state=state)

    assert result.success
    assert effect is CallEffect.CONTINUE
    assert tool.ran is True


@pytest.mark.asyncio
async def test_a_paused_call_waits_for_the_answer_and_runs():
    tool = _WriteTool()
    manager = ToolManager(_registry(tool))
    state = _state()
    prepared = manager.prepare_call(_call("write_stuff"), state)

    finishing = asyncio.create_task(
        manager.finish_call(prepared, state=state),
    )
    await asyncio.sleep(0)  # let the finish reach its wait
    assert manager.answer_call("c1", [PromptAnswer(choice=0)]) is True
    result, effect = await finishing

    assert result.success
    assert effect is CallEffect.CONTINUE
    assert tool.ran is True


@pytest.mark.asyncio
async def test_a_declined_pause_finishes_cancelled():
    tool = _WriteTool()
    manager = ToolManager(_registry(tool))
    state = _state()
    prepared = manager.prepare_call(_call("write_stuff"), state)

    assert manager.answer_call("c1", None) is True
    result, effect = await manager.finish_call(prepared, state=state)

    assert result.success is False
    assert effect is CallEffect.CANCELLED
    assert tool.ran is False


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_available_call_runs_and_carries_the_call_id():
    tool = _EchoTool()
    manager = ToolManager(_registry(tool))
    decision = ToolDecision(Permission(ActionType.READ, RiskLevel.SAFE), Decision.ALLOW)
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
        decision=ToolDecision(Permission(ActionType.READ, RiskLevel.SAFE), Decision.ALLOW),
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
        decision=ToolDecision(Permission(ActionType.READ, RiskLevel.SAFE), Decision.ALLOW),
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
        decision=ToolDecision(Permission(ActionType.WRITE, RiskLevel.MUTATING), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.WRITE, RiskLevel.MUTATING), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.READ, RiskLevel.SAFE), Decision.ALLOW),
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
        decision=ToolDecision(Permission(ActionType.READ, RiskLevel.SAFE), Decision.ALLOW),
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
        decision=ToolDecision(Permission(ActionType.READ, RiskLevel.SAFE), Decision.DENY),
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
        decision=ToolDecision(Permission(ActionType.INTERACT, RiskLevel.SAFE), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.WRITE, RiskLevel.MUTATING), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.WRITE, RiskLevel.MUTATING), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.INTERACT, RiskLevel.SAFE), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.INTERACT, RiskLevel.SAFE), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.INTERACT, RiskLevel.SAFE), Decision.ASK),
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
        decision=ToolDecision(Permission(ActionType.INTERACT, RiskLevel.SAFE), Decision.ASK),
        questions=(question,),
        declined=True,
    )

    assert effect is CallEffect.CANCELLED
    assert result.metadata["declined"] is True
    assert result.metadata["questions"] == [question.to_dict()]
    assert tool.ran is False

class _CountingTool(_EchoTool):
    name = "counting"

    def __init__(self) -> None:
        super().__init__()
        self.analyses = 0

    def analyze_call(self, **kwargs):
        self.analyses += 1
        return super().analyze_call(**kwargs)


@pytest.mark.asyncio
async def test_prepare_and_finish_analyze_the_call_once():
    tool = _CountingTool()
    manager = ToolManager(_registry(tool))
    state = _state()
    call = ToolCall(
        tool_id="c1",
        tool_name=tool.name,
        parameters={"message": "hi"},
    )
    prepared = manager.prepare_call(call, state)
    assert isinstance(prepared, DirectCall)
    assert prepared.decision.analysis is not None
    result, _ = await manager.finish_call(prepared, state=state)
    assert result.success
    assert tool.analyses == 1


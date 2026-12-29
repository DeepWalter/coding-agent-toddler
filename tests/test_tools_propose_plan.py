"""Tests for the markdown ``propose_plan`` tool."""

from __future__ import annotations

import pytest

from toddler.agent.state import AgentState
from toddler.tools import hidden_tool_names
from toddler.tools.base import AgentMode
from toddler.tools.builtin.plan import (
    PROPOSE_PLAN_NAME,
    Plan,
    PlanValidationError,
    ProposePlanTool,
)
from toddler.tools.policy import ActionType, Permission, PermissionMode, RiskLevel
from toddler.tools.prompts import ChoiceLevel, ChoiceType


def _tool() -> ProposePlanTool:
    return ProposePlanTool()


# ---------------------------------------------------------------------------
# Plan.from_arguments
# ---------------------------------------------------------------------------


def test_from_arguments_builds_a_markdown_plan():
    plan = Plan.from_arguments(
        {
            "title": "  Fix   auth ",
            "plan_markdown": "\n## Plan\n\nDo the thing.\n",
        },
    )
    assert plan.title == "Fix auth"
    assert plan.markdown == "## Plan\n\nDo the thing."


def test_from_arguments_rejects_an_empty_title():
    with pytest.raises(PlanValidationError, match="title"):
        Plan.from_arguments(
            {"title": "  ", "plan_markdown": "# Body"},
        )


def test_from_arguments_rejects_an_empty_plan():
    with pytest.raises(PlanValidationError, match="plan_markdown"):
        Plan.from_arguments(
            {"title": "T", "plan_markdown": "   "},
        )


def test_from_arguments_rejects_non_string_values():
    with pytest.raises(PlanValidationError, match="title"):
        Plan.from_arguments(
            {"title": 3, "plan_markdown": "# Body"},
        )
    with pytest.raises(PlanValidationError, match="plan_markdown"):
        Plan.from_arguments(
            {"title": "T", "plan_markdown": None},
        )


# ---------------------------------------------------------------------------
# Tool schema and prompt
# ---------------------------------------------------------------------------


def test_the_call_carries_title_and_markdown_only():
    schema = _tool().to_api_schema()["function"]["parameters"]
    assert schema["required"] == ["title", "plan_markdown"]
    assert set(schema["properties"]) == {"title", "plan_markdown"}


def test_the_prompt_carries_the_plan_as_markdown():
    prompt = _tool().build_call_prompt(
        title="Fix auth", plan_markdown="# Plan\n\nDo it.",
    )
    assert prompt.title == "Approve this plan?"
    assert prompt.content == "# Plan\n\nDo it."
    assert prompt.content_format == "markdown"
    assert prompt.description == "Fix auth"
    # The plan offers the ordinary decision plus the run-automatic
    # approval; the loop resolves the row into the gating mode it
    # injects, and the tool applies it in execute.
    assert prompt.choices.type is ChoiceType.SINGLE
    assert [row.level for row in prompt.choices.data] == [
        ChoiceLevel.APPROVE,
        ChoiceLevel.APPROVE_AUTO,
        ChoiceLevel.DENY,
        ChoiceLevel.FEEDBACK,
    ]


def test_an_invalid_plan_never_builds_a_card():
    tool = _tool()
    with pytest.raises(PlanValidationError):
        tool.build_call_prompt(title="", plan_markdown="# Body")
    with pytest.raises(PlanValidationError):
        tool.build_call_prompt(title="T", plan_markdown="  ")


# ---------------------------------------------------------------------------
# Tool behaviour
# ---------------------------------------------------------------------------


def test_the_tool_is_interactive_and_drawn():
    tool = _tool()
    assert tool.permission == Permission(ActionType.INTERACT, RiskLevel.SAFE)
    assert tool.visible is True
    assert tool.available_modes == frozenset({AgentMode.PLAN})
    assert PROPOSE_PLAN_NAME not in hidden_tool_names()
    assert "Available in PLAN mode only" in tool.description


@pytest.mark.asyncio
async def test_execute_returns_the_execution_contract_and_arms_execution():
    state = AgentState(mode=AgentMode.PLAN)

    result = await _tool().execute(
        title="Fix auth", plan_markdown="# Plan\n\nDo it.",
        agent_state=state,
    )

    assert result.success
    assert "approved" in result.output
    assert "todo_write" in result.output
    assert "in order" in result.output
    assert state.mode == AgentMode.EXECUTE


@pytest.mark.asyncio
async def test_a_granted_permission_mode_changes_both_fields_once():
    state = AgentState(mode=AgentMode.PLAN)
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    result = await _tool().execute(
        title="T", plan_markdown="# Plan",
        agent_state=state,
        permission_mode=PermissionMode.AUTO,
    )

    assert result.success
    assert state.mode is AgentMode.EXECUTE
    assert state.permission_mode is PermissionMode.AUTO
    # One logical change, one notification.
    assert seen == [state]


@pytest.mark.asyncio
async def test_no_permission_mode_leaves_gating_alone():
    state = AgentState(
        mode=AgentMode.PLAN,
        permission_mode=PermissionMode.AUTO,
    )

    result = await _tool().execute(
        title="T", plan_markdown="# Plan", agent_state=state,
    )

    assert result.success
    assert state.mode is AgentMode.EXECUTE
    assert state.permission_mode is PermissionMode.AUTO


@pytest.mark.asyncio
async def test_a_malformed_plan_leaves_the_turn_in_plan():
    state = AgentState(mode=AgentMode.PLAN)

    result = await _tool().execute(
        title="T", plan_markdown="", agent_state=state,
        permission_mode=PermissionMode.AUTO,
    )

    assert not result.success
    assert "plan_markdown" in result.error
    assert state.mode is AgentMode.PLAN
    assert state.permission_mode is PermissionMode.MANUAL


@pytest.mark.asyncio
async def test_a_direct_call_without_a_turn_fails_cleanly():
    result = await _tool().execute(
        title="T", plan_markdown="# Plan",
    )

    assert not result.success
    assert "without one" in (result.error or "")

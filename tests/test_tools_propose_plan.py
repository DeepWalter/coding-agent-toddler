"""Tests for the markdown ``propose_plan`` tool."""

from __future__ import annotations

import pytest

from toddler.agent.loop_state import AgentLoopState
from toddler.tools import HIDDEN_TOOL_NAMES
from toddler.tools.base import AgentMode
from toddler.tools.plan import (
    PROPOSE_PLAN_NAME,
    Plan,
    PlanValidationError,
    ProposePlanTool,
)
from toddler.tools.policy import Permission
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
    # approval; the loop applies the gating change after success.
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
    assert tool.permission is Permission.INTERACT
    assert tool.visible is True
    assert tool.available_modes == frozenset({AgentMode.PLAN})
    assert PROPOSE_PLAN_NAME not in HIDDEN_TOOL_NAMES
    assert "Available in PLAN mode only" in tool.description


@pytest.mark.asyncio
async def test_execute_returns_the_execution_contract_and_arms_execution():
    state = AgentLoopState(mode=AgentMode.PLAN)

    result = await _tool().execute(
        title="Fix auth", plan_markdown="# Plan\n\nDo it.",
        loop_state=state,
    )

    assert result.success
    assert "approved" in result.output
    assert "todo_write" in result.output
    assert "in order" in result.output
    assert state.mode == AgentMode.EXECUTE


@pytest.mark.asyncio
async def test_a_malformed_plan_leaves_the_turn_in_plan():
    state = AgentLoopState(mode=AgentMode.PLAN)

    result = await _tool().execute(
        title="T", plan_markdown="", loop_state=state,
    )

    assert not result.success
    assert "plan_markdown" in result.error
    assert state.mode == AgentMode.PLAN


@pytest.mark.asyncio
async def test_a_direct_call_without_a_turn_fails_cleanly():
    result = await _tool().execute(
        title="T", plan_markdown="# Plan",
    )

    assert not result.success
    assert "without one" in (result.error or "")

"""Tests for the ``enter_plan_mode`` tool."""

from __future__ import annotations

import pytest

from toddler.agent.loop_state import AgentLoopState
from toddler.tools import HIDDEN_TOOL_NAMES
from toddler.tools.base import (
    CALL_DESCRIPTION_PARAM,
    CALL_DESCRIPTION_USAGE,
    MODE_EXECUTE,
    MODE_PLAN,
)
from toddler.tools.plan import ENTER_PLAN_MODE_NAME, EnterPlanModeTool
from toddler.tools.policy import Permission


def _tool() -> EnterPlanModeTool:
    return EnterPlanModeTool()


# ---------------------------------------------------------------------------
# Tool schema
# ---------------------------------------------------------------------------


def test_the_call_takes_no_arguments():
    schema = _tool().to_api_schema()["function"]["parameters"]
    assert schema["properties"] == {}
    assert schema["required"] == []
    assert CALL_DESCRIPTION_PARAM not in schema["properties"]


def test_the_description_carries_no_call_description_usage_line():
    function = _tool().to_api_schema()["function"]
    assert CALL_DESCRIPTION_USAGE not in function["description"]


# ---------------------------------------------------------------------------
# Tool behaviour
# ---------------------------------------------------------------------------


def test_the_tool_is_read_only_and_drawn():
    tool = _tool()
    assert tool.name == ENTER_PLAN_MODE_NAME
    assert tool.require_description_parameter is False
    assert tool.permission is Permission.READ
    assert tool.visible is True
    assert tool.available_modes == frozenset({MODE_EXECUTE})
    assert ENTER_PLAN_MODE_NAME not in HIDDEN_TOOL_NAMES
    assert "Available in EXECUTE mode only" in tool.description


@pytest.mark.asyncio
async def test_execute_switches_the_turn_into_plan():
    state = AgentLoopState(mode=MODE_EXECUTE)

    result = await _tool().execute(loop_state=state)

    assert result.success
    assert result.tool_name == ENTER_PLAN_MODE_NAME
    assert "Plan mode is active" in result.output
    assert "Research" in result.output
    assert "propose_plan" in result.output
    assert state.mode == MODE_PLAN
    assert state.plan_entries == 1


@pytest.mark.asyncio
async def test_a_direct_call_without_a_turn_fails_cleanly():
    result = await _tool().execute()

    assert not result.success
    assert "without one" in (result.error or "")

"""Tests for the ``enter_plan_mode`` tool."""

from __future__ import annotations

import pytest

from toddler.tools import HIDDEN_TOOL_NAMES
from toddler.tools.base import (
    CALL_DESCRIPTION_PARAM,
    CALL_DESCRIPTION_USAGE,
    MODE_EXECUTE,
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
async def test_execute_returns_the_research_contract():
    result = await _tool().execute()
    assert result.success
    assert result.tool_name == ENTER_PLAN_MODE_NAME
    assert "Plan mode is active" in result.output
    assert "Research" in result.output
    assert "propose_plan" in result.output

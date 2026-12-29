"""Tests for the general todo list — validation, state, and the tool."""

from __future__ import annotations

import pytest

from tests.mocks import (
    MockLLMProvider,
    text_response,
    tool_use_response,
)
from toddler.agent.events import TodoUpdate
from toddler.agent.state import AgentState
from toddler.config.settings import Settings
from toddler.session.database import SQLiteDatabase
from toddler.session.manager import SessionManager
from toddler.session.storage import StorageManager
from toddler.tools import hidden_tool_names
from toddler.tools.base import AgentMode
from toddler.tools.builtin.todo import (
    MAX_TODOS,
    TODO_STATUSES,
    TodoItem,
    TodoState,
    TodoStatus,
    TodoValidationError,
    TodoWriteTool,
    has_unfinished_todos,
    parse_todos,
)
from toddler.tools.policy import ActionType, Permission, RiskLevel

# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_parse_todos_normalizes_content():
    items = parse_todos([
        {"content": "  first   item ", "status": "in_progress"},
        {"content": "second item", "status": "pending"},
    ])
    assert items == (
        TodoItem("first item", TodoStatus.IN_PROGRESS),
        TodoItem("second item", TodoStatus.PENDING),
    )


def test_parse_todos_empty_list_is_valid():
    assert parse_todos([]) == ()


def test_parse_todos_rejects_more_than_the_cap():
    raw = [
        {"content": f"item {i}", "status": "pending"}
        for i in range(MAX_TODOS + 1)
    ]
    with pytest.raises(TodoValidationError, match="at most"):
        parse_todos(raw)


def test_parse_todos_rejects_two_in_progress():
    with pytest.raises(TodoValidationError, match="At most one"):
        parse_todos([
            {"content": "one", "status": "in_progress"},
            {"content": "two", "status": "in_progress"},
        ])


def test_parse_todos_rejects_unknown_status():
    with pytest.raises(TodoValidationError, match="status must be one of"):
        parse_todos([{"content": "one", "status": "doing"}])


def test_parse_todos_rejects_empty_content():
    with pytest.raises(TodoValidationError, match="must not be empty"):
        parse_todos([{"content": "   ", "status": "pending"}])


def test_parse_todos_rejects_non_list():
    with pytest.raises(TodoValidationError, match="must be an array"):
        parse_todos("nope")


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


def test_todo_state_emits_only_when_the_list_changes():
    state = TodoState()
    assert state.take_update() is None

    items = (TodoItem("one", TodoStatus.PENDING),)
    state.replace(items)
    assert state.take_update() == items
    assert state.take_update() is None

    state.replace(items)
    assert state.take_update() is None

    state.replace(())
    assert state.take_update() == ()


def test_todo_state_reset_clears_the_snapshot():
    state = TodoState()
    state.replace((TodoItem("one", TodoStatus.PENDING),))
    state.take_update()
    state.reset()
    assert state.items == ()
    assert state.take_update() is None


# ---------------------------------------------------------------------------
# has_unfinished_todos — the shared predicate
# ---------------------------------------------------------------------------


def test_every_status_has_its_reminder_marker():
    """The marker is bound to the status, so a new status cannot ship
    without deciding how the reminder renders it."""
    assert {status: status.marker for status in TodoStatus} == {
        TodoStatus.PENDING: "[ ]",
        TodoStatus.IN_PROGRESS: "[>]",
        TodoStatus.COMPLETED: "[x]",
    }


def test_has_unfinished_todos_is_false_for_an_empty_list():
    assert has_unfinished_todos(()) is False


def test_has_unfinished_todos_is_true_for_a_pending_item():
    items = (TodoItem("later", TodoStatus.PENDING),)
    assert has_unfinished_todos(items) is True


def test_has_unfinished_todos_is_true_for_an_in_progress_item():
    items = (TodoItem("now", TodoStatus.IN_PROGRESS),)
    assert has_unfinished_todos(items) is True


def test_has_unfinished_todos_is_false_when_every_item_is_completed():
    items = (
        TodoItem("one", TodoStatus.COMPLETED),
        TodoItem("two", TodoStatus.COMPLETED),
    )
    assert has_unfinished_todos(items) is False


def test_has_unfinished_todos_ignores_completed_items_before_an_open_one():
    items = (
        TodoItem("one", TodoStatus.COMPLETED),
        TodoItem("two", TodoStatus.PENDING),
    )
    assert has_unfinished_todos(items) is True


# ---------------------------------------------------------------------------
# Tool
# ---------------------------------------------------------------------------


def test_tool_is_bookkeeping_only():
    tool = TodoWriteTool()
    assert tool.permission == Permission(ActionType.READ, RiskLevel.SAFE)
    assert tool.visible is False
    assert tool.available_modes == frozenset({AgentMode.EXECUTE})
    assert "Available in EXECUTE mode only" in tool.description
    assert "todo_write" in hidden_tool_names()


def test_tool_schema_uses_the_status_vocabulary():
    tool = TodoWriteTool()
    props = tool.parameters["properties"]["todos"]["items"]["properties"]
    assert props["status"]["enum"] == list(TODO_STATUSES)
    # The call carries no call-description parameter.
    assert "description" not in tool.to_api_schema()["function"]["parameters"][
        "properties"
    ]


def _turn_state() -> AgentState:
    return AgentState(mode=AgentMode.EXECUTE)


@pytest.mark.asyncio
async def test_tool_execute_replaces_the_turn_state():
    state = _turn_state()
    tool = TodoWriteTool()

    result = await tool.execute(
        todos=[
            {"content": "one", "status": "in_progress"},
            {"content": "two", "status": "pending"},
        ],
        agent_state=state,
    )

    assert result.success
    assert state.todos.items == (
        TodoItem("one", TodoStatus.IN_PROGRESS),
        TodoItem("two", TodoStatus.PENDING),
    )
    assert "2 items" in result.output


@pytest.mark.asyncio
async def test_tool_execute_clears_with_an_empty_list():
    state = _turn_state()
    state.todos.replace((TodoItem("one", TodoStatus.PENDING),))
    tool = TodoWriteTool()

    result = await tool.execute(todos=[], agent_state=state)

    assert result.success
    assert state.todos.items == ()
    assert "cleared" in result.output


@pytest.mark.asyncio
async def test_tool_execute_returns_a_correctable_error():
    state = _turn_state()
    tool = TodoWriteTool()

    result = await tool.execute(
        todos=[
            {"content": "one", "status": "in_progress"},
            {"content": "two", "status": "in_progress"},
        ],
        agent_state=state,
    )

    assert not result.success
    assert "At most one" in result.error
    assert state.todos.items == ()


@pytest.mark.asyncio
async def test_the_tool_holds_no_state_between_calls():
    """The target list is the caller's, per call — the tool is a pure
    ``(parameters, state) -> result`` function."""
    tool = TodoWriteTool()
    first = _turn_state()
    second = _turn_state()

    await tool.execute(
        todos=[{"content": "first", "status": "pending"}],
        agent_state=first,
    )
    await tool.execute(
        todos=[{"content": "second", "status": "pending"}],
        agent_state=second,
    )

    assert [item.content for item in first.todos.items] == ["first"]
    assert [item.content for item in second.todos.items] == ["second"]


@pytest.mark.asyncio
async def test_a_direct_call_without_a_turn_fails_cleanly():
    result = await TodoWriteTool().execute(
        todos=[{"content": "one", "status": "pending"}],
    )

    assert not result.success
    assert "without one" in (result.error or "")


# ---------------------------------------------------------------------------
# Session integration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_emits_todo_update_after_the_call(tmp_path):
    """A todo_write call lands as one TodoUpdate, and the list survives."""
    db = SQLiteDatabase(tmp_path / "todo.db")
    db.open()
    settings = Settings(session_dir=tmp_path, streaming_enabled=False)
    llm = MockLLMProvider([
        tool_use_response(
            "todo_write",
            {"todos": [
                {"content": "first", "status": "in_progress"},
                {"content": "second", "status": "pending"},
            ]},
            tool_id="todo-1",
        ),
        text_response("Done."),
    ])
    mgr = SessionManager(
        settings=settings,
        storage_manager=StorageManager(db),
        llm=llm,
    )
    await mgr.resolve()

    events = []
    async for event in mgr.process_turn("do two things"):
        events.append(event)

    updates = [e for e in events if isinstance(e, TodoUpdate)]
    assert len(updates) == 1
    assert updates[0].items == (
        TodoItem("first", TodoStatus.IN_PROGRESS),
        TodoItem("second", TodoStatus.PENDING),
    )
    assert mgr.todos == updates[0].items

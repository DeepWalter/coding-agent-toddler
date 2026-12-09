"""The turn-scoped AgentLoopState — mode, todos, and the reminder choice."""

from __future__ import annotations

from toddler.agent.loop_state import AgentLoopState
from toddler.tools.base import AgentMode
from toddler.tools.todo import TodoItem, TodoState, TodoStatus


def _state(*items: TodoItem, mode: str = AgentMode.EXECUTE) -> AgentLoopState:
    todos = TodoState()
    todos.replace(items)
    return AgentLoopState(mode=mode, todos=todos)


def test_a_default_state_is_execute_with_no_todos():
    state = AgentLoopState(mode=AgentMode.EXECUTE)
    assert state.is_plan is False
    assert state.has_open_todos is False
    assert state.plan_entries == 0
    assert state.request_reminder() is None


def test_is_plan_reads_the_mode():
    assert AgentLoopState(mode=AgentMode.PLAN).is_plan is True
    assert AgentLoopState(mode=AgentMode.EXECUTE).is_plan is False


def test_has_open_todos_is_true_for_pending_and_in_progress():
    assert _state(
        TodoItem("a", TodoStatus.PENDING),
    ).has_open_todos is True
    assert _state(
        TodoItem("a", TodoStatus.IN_PROGRESS),
    ).has_open_todos is True


def test_has_open_todos_is_false_for_completed_and_empty():
    assert _state(TodoItem("a", TodoStatus.COMPLETED)).has_open_todos is False
    assert _state().has_open_todos is False


def test_plan_always_carries_the_plan_reminder():
    reminder = _state(mode=AgentMode.PLAN).request_reminder()
    assert reminder is not None
    assert "Current mode: PLAN" in reminder
    assert "</system-reminder>" in reminder


def test_plan_carries_the_reminder_even_with_completed_todos():
    state = _state(TodoItem("a", TodoStatus.COMPLETED), mode=AgentMode.PLAN)
    reminder = state.request_reminder()
    assert reminder is not None
    assert "Current mode: PLAN" in reminder


def test_execute_carries_the_todo_reminder_only_while_unfinished():
    state = _state(
        TodoItem("done", TodoStatus.COMPLETED),
        TodoItem("open", TodoStatus.PENDING),
    )
    reminder = state.request_reminder()
    assert reminder is not None
    assert "Current mode: EXECUTE. Todo list:" in reminder
    assert "- [x] done" in reminder
    assert "- [ ] open" in reminder


def test_execute_produces_no_reminder_when_all_completed_or_empty():
    assert _state(TodoItem("done", TodoStatus.COMPLETED)).request_reminder() is None
    assert _state().request_reminder() is None


def test_the_reminder_reads_the_list_live():
    """The state holds the shared TodoState, so a todo_write is seen."""
    todos = TodoState()
    state = AgentLoopState(mode=AgentMode.EXECUTE, todos=todos)
    assert state.request_reminder() is None
    todos.replace((TodoItem("new", TodoStatus.IN_PROGRESS),))
    reminder = state.request_reminder()
    assert reminder is not None and "- [>] new" in reminder

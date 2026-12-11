"""The agent's long-lived AgentState — mode, gating, todos, and reminders."""

from __future__ import annotations

from toddler.agent.state import AgentState
from toddler.tools.base import AgentMode
from toddler.tools.builtin.todo import TodoItem, TodoStatus
from toddler.tools.policy import PermissionMode


def _state(
    *items: TodoItem,
    mode: AgentMode = AgentMode.EXECUTE,
    permission_mode: PermissionMode = PermissionMode.MANUAL,
) -> AgentState:
    state = AgentState(mode=mode, permission_mode=permission_mode)
    state.todos.replace(items)
    return state


# ---------------------------------------------------------------------------
# Defaults and derived state
# ---------------------------------------------------------------------------


def test_a_default_state_is_execute_manual_with_no_todos():
    state = AgentState()
    assert state.mode is AgentMode.EXECUTE
    assert state.permission_mode is PermissionMode.MANUAL
    assert state.is_plan is False
    assert state.has_open_todos is False
    assert state.plan_entries == 0
    assert state.request_reminder() is None


def test_is_plan_reads_the_mode():
    assert _state(mode=AgentMode.PLAN).is_plan is True
    assert _state(mode=AgentMode.EXECUTE).is_plan is False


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


# ---------------------------------------------------------------------------
# Observers
# ---------------------------------------------------------------------------


def test_a_mode_write_notifies_once():
    state = AgentState()
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.mode = AgentMode.PLAN
    assert seen == [state]
    assert state.mode is AgentMode.PLAN


def test_a_permission_write_notifies_once():
    state = AgentState()
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.permission_mode = PermissionMode.AUTO
    assert seen == [state]
    assert state.permission_mode is PermissionMode.AUTO


def test_an_update_changing_both_notifies_once():
    state = AgentState()
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.update(
        mode=AgentMode.PLAN,
        permission_mode=PermissionMode.AUTO,
    )

    assert seen == [state]
    assert state.mode is AgentMode.PLAN
    assert state.permission_mode is PermissionMode.AUTO


def test_update_with_nothing_new_notifies_nobody():
    state = AgentState()
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.update(mode=AgentMode.EXECUTE)
    state.update(permission_mode=PermissionMode.MANUAL)
    state.update()

    assert seen == []


def test_update_with_one_new_field_notifies_once():
    state = AgentState()
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.update(
        mode=AgentMode.EXECUTE,
        permission_mode=PermissionMode.AUTO,
    )

    assert seen == [state]


# ---------------------------------------------------------------------------
# Plan entry
# ---------------------------------------------------------------------------


def test_enter_plan_sets_the_mode_and_pins_manual_atomically():
    state = AgentState(permission_mode=PermissionMode.AUTO)
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.enter_plan()

    assert state.mode is AgentMode.PLAN
    assert state.permission_mode is PermissionMode.MANUAL
    assert seen == [state]


def test_enter_plan_from_manual_still_notifies_once():
    state = AgentState()
    seen: list[AgentState] = []
    state.add_observer(seen.append)

    state.enter_plan()

    assert seen == [state]


# ---------------------------------------------------------------------------
# Reminders
# ---------------------------------------------------------------------------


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
    assert _state(
        TodoItem("done", TodoStatus.COMPLETED),
    ).request_reminder() is None
    assert _state().request_reminder() is None


def test_the_reminder_reads_the_list_live():
    """The state holds the shared TodoState, so a todo_write is seen."""
    state = AgentState()
    assert state.request_reminder() is None
    state.todos.replace((TodoItem("new", TodoStatus.IN_PROGRESS),))
    reminder = state.request_reminder()
    assert reminder is not None and "- [>] new" in reminder

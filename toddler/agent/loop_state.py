"""The live state one agent turn runs against.

The system prompt and the tool registry are static for the whole
conversation; this object carries what changes while the loop runs.  The
session creates it per turn, the control tools write it, and the loop
reads it.

``mode`` is always ``AgentMode.EXECUTE`` or ``AgentMode.PLAN``.  The session seeds
it from ``SessionStateMachine.next_pending_mode`` at turn start; the
machine's ``IDLE``/``RUNNING``/``FINISHED`` lifecycle never reaches a
turn.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from toddler.context.reminders import plan_mode_reminder, todo_reminder
from toddler.tools.base import AgentMode
from toddler.tools.policy import PermissionManager, PermissionMode
from toddler.tools.todo import TodoState, has_unfinished_todos

__all__ = ["AgentLoopState"]


@dataclass
class AgentLoopState:
    """Mode, todos, plan entries, and gating for one turn.

    ``todos`` is the turn's live list — a fresh :class:`TodoState` per
    turn, written by the ``todo_write`` tool.  ``permission_manager`` is
    the session's shared manager, so the gating mode read here is the
    same one ``/mode`` writes.
    """

    mode: AgentMode
    todos: TodoState = field(default_factory=TodoState)
    plan_entries: int = 0
    permission_manager: PermissionManager = field(
        default_factory=PermissionManager, repr=False,
    )

    @property
    def permission_mode(self) -> PermissionMode:
        """The live gating mode — the session's manager, not a copy."""
        return self.permission_manager.mode

    @permission_mode.setter
    def permission_mode(self, mode: PermissionMode) -> None:
        self.permission_manager.set_mode(mode)

    @property
    def has_open_todos(self) -> bool:
        """Whether any item is pending or in progress."""
        return has_unfinished_todos(self.todos.items)

    @property
    def is_plan(self) -> bool:
        """Whether the turn is researching in PLAN."""
        return self.mode == AgentMode.PLAN

    def request_reminder(self) -> str | None:
        """The request-only tail reminder for the current state.

        PLAN always carries one; EXECUTE carries the todo list only while
        it has unfinished items.  The context manager appends the text to
        a copy of the last message — it is never stored.
        """
        if self.mode == AgentMode.PLAN:
            return plan_mode_reminder()
        items = self.todos.items
        return todo_reminder(items) if has_unfinished_todos(items) else None

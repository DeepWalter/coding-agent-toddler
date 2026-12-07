"""The live state one agent turn runs against.

The system prompt and the tool registry are static for the whole
conversation; this object carries what changes while the loop runs.  The
session creates it per turn, the session writes the mode at the two
transitions, and the ``todo_write`` tool writes the list; the loop only
reads it.

``mode`` is always ``MODE_EXECUTE`` or ``MODE_PLAN``.  The machine's
``IDLE`` and ``FINISHED`` states are cross-turn bookends and never reach
a turn, and ``plan_pending`` is resolved by ``begin_turn`` before the
state is built.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from toddler.context.reminders import plan_mode_reminder, todo_reminder
from toddler.tools.base import MODE_PLAN
from toddler.tools.todo import TodoState, has_unfinished_todos

__all__ = ["AgentLoopState"]


@dataclass
class AgentLoopState:
    """Mode, todos, and plan entries for one turn.

    ``todos`` is the session's shared :class:`TodoState`: the object
    outlives the turn so the statically registered ``todo_write`` tool
    keeps its target, while the contents are reset at every turn start.
    """

    mode: str
    todos: TodoState = field(default_factory=TodoState)
    plan_entries: int = 0

    @property
    def has_open_todos(self) -> bool:
        """Whether any item is pending or in progress."""
        return has_unfinished_todos(self.todos.items)

    @property
    def is_plan(self) -> bool:
        """Whether the turn is researching in PLAN."""
        return self.mode == MODE_PLAN

    def request_reminder(self) -> str | None:
        """The request-only tail reminder for the current state.

        PLAN always carries one; EXECUTE carries the todo list only while
        it has unfinished items.  The context manager appends the text to
        a copy of the last message — it is never stored.
        """
        if self.mode == MODE_PLAN:
            return plan_mode_reminder()
        items = self.todos.items
        return todo_reminder(items) if has_unfinished_todos(items) else None

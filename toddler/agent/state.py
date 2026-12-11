"""The agent's long-lived runtime state.

The system prompt and the tool registry are static for the whole
conversation; this object carries what changes while the agent runs.  The
loop constructs it once and owns it for the conversation's lifetime — the
control tools write it, and the loop reads it.

Mode and permission mode persist across turns: an unapproved plan stays
open, and gating is not silently reset.  Only the turn-scoped values —
``todos`` and ``plan_entries`` — are reset by the loop at the start of
every run.
"""

from __future__ import annotations

from collections.abc import Callable

from toddler.context.reminders import plan_mode_reminder, todo_reminder
from toddler.tools.base import AgentMode
from toddler.tools.builtin.todo import TodoState, has_unfinished_todos
from toddler.tools.policy import PermissionMode

__all__ = ["AgentState"]


class AgentState:
    """The agent's runtime state: mode, gating, todos, and plan entries.

    Every write funnels through :meth:`update`, which applies all
    requested fields and then notifies each observer once — a single
    logical change (a tool call that flips mode and gating together)
    reaches the UI as one event, never two.  Observers are synchronous
    and must not block; the web session's callback only enqueues a
    ``session_info`` broadcast.
    """

    def __init__(
        self,
        *,
        mode: AgentMode = AgentMode.EXECUTE,
        permission_mode: PermissionMode = PermissionMode.MANUAL,
    ) -> None:
        self._mode = mode
        self._permission_mode = permission_mode
        self._observers: list[Callable[[AgentState], None]] = []

        #: The turn's live todo list — reset by the loop at turn start.
        self.todos = TodoState()

        #: How many times this turn has entered PLAN.  Reset by the loop
        #: at turn start; a turn that starts in PLAN has already spent
        #: its cycle.
        self.plan_entries = 0

    # ------------------------------------------------------------------
    # Mode and gating
    # ------------------------------------------------------------------

    @property
    def mode(self) -> AgentMode:
        """The operating mode tool calls currently run in."""
        return self._mode

    @mode.setter
    def mode(self, mode: AgentMode) -> None:
        self.update(mode=mode)

    @property
    def permission_mode(self) -> PermissionMode:
        """The live gating mode the permission policy reads."""
        return self._permission_mode

    @permission_mode.setter
    def permission_mode(self, mode: PermissionMode) -> None:
        self.update(permission_mode=mode)

    def add_observer(
        self, observer: Callable[[AgentState], None],
    ) -> None:
        """Register *observer*; called after every state change."""
        self._observers.append(observer)

    def update(
        self,
        *,
        mode: AgentMode | None = None,
        permission_mode: PermissionMode | None = None,
    ) -> None:
        """Apply every requested field, then notify once.

        A no-op update — the same values reassigned — notifies nobody,
        so a redundant write cannot produce a spurious UI frame.
        """
        changed = False
        if mode is not None and mode != self._mode:
            self._mode = mode
            changed = True
        if (
            permission_mode is not None
            and permission_mode != self._permission_mode
        ):
            self._permission_mode = permission_mode
            changed = True
        if changed:
            self._notify()

    def enter_plan(self) -> None:
        """Enter PLAN with gating pinned to MANUAL, atomically.

        The gating pin is part of the same logical change: a plan
        researches before anything runs, so the safe baseline applies
        from the entry itself — one update, one notification.
        """
        self.update(
            mode=AgentMode.PLAN,
            permission_mode=PermissionMode.MANUAL,
        )

    def _notify(self) -> None:
        for observer in self._observers:
            observer(self)

    # ------------------------------------------------------------------
    # Derived state
    # ------------------------------------------------------------------

    @property
    def has_open_todos(self) -> bool:
        """Whether any item is pending or in progress."""
        return has_unfinished_todos(self.todos.items)

    @property
    def is_plan(self) -> bool:
        """Whether the agent is researching in PLAN."""
        return self._mode == AgentMode.PLAN

    def request_reminder(self) -> str | None:
        """The request-only tail reminder for the current state.

        PLAN always carries one; EXECUTE carries the todo list only while
        it has unfinished items.  The context manager appends the text to
        a copy of the last message — it is never stored.
        """
        if self.is_plan:
            return plan_mode_reminder()
        items = self.todos.items
        return todo_reminder(items) if has_unfinished_todos(items) else None

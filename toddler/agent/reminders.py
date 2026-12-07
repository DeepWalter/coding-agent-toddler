"""Reminder text for the live mode and todo list.

The tags and the mechanics of appending live in
:mod:`toddler.context.reminders`; this module builds the text from the
agent's live state.  It imports :mod:`toddler.tools.todo` for the item
shape, which is why it cannot move into ``context/``: importing the
tools package from there would register the whole catalog at import
time — the coupling the prompt builder already avoids.
"""

from __future__ import annotations

from collections.abc import Sequence

from toddler.context.reminders import REMINDER_CLOSE, REMINDER_OPEN
from toddler.tools.todo import TodoItem, TodoStatus

__all__ = [
    "plan_mode_reminder",
    "todo_reminder",
]

#: One prefix per todo status, as the reminder renders it.
_STATUS_MARKERS: dict[TodoStatus, str] = {
    TodoStatus.COMPLETED: "[x]",
    TodoStatus.IN_PROGRESS: "[>]",
    TodoStatus.PENDING: "[ ]",
}


def plan_mode_reminder() -> str:
    """The reminder appended while the turn is in PLAN mode."""
    return "\n".join([
        REMINDER_OPEN,
        "Current mode: PLAN — research only. Do not modify files or run "
        "mutating",
        "commands. Use read/search tools; when you have enough context, call",
        "propose_plan with the complete plan. enter_plan_mode and todo_write "
        "are",
        "unavailable in PLAN.",
        REMINDER_CLOSE,
    ])


def todo_reminder(items: Sequence[TodoItem]) -> str:
    """The reminder appended while an EXECUTE turn has unfinished todos."""
    lines = [
        REMINDER_OPEN,
        "Current mode: EXECUTE. Todo list:",
    ]
    lines.extend(
        f"- {_STATUS_MARKERS[item.status]} {item.content}" for item in items
    )
    lines.append(
        "Keep it current with todo_write; mark an item completed as soon as "
        "it is done."
    )
    lines.append(REMINDER_CLOSE)
    return "\n".join(lines)

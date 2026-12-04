"""Request-only system reminders — live mode and todo state on the tail.

The system prompt and the tool registry are static for the whole
conversation so the provider's prefix cache survives mode changes.  The
state that used to live in the prompt — which mode the turn runs in, which
todos are open — rides a ``<system-reminder>`` appended to the last message
of each request instead: the user input at the start of a turn, or the last
tool result after it.  Reminders are never written to the context buffer,
so they cannot reach storage, transcripts, or the next request's prefix.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace

from toddler.llm import Message, MessageBlock
from toddler.tools.todo import TodoItem, TodoStatus

__all__ = [
    "REMINDER_CLOSE",
    "REMINDER_OPEN",
    "append_reminder",
    "plan_mode_reminder",
    "todo_reminder",
]

logger = logging.getLogger(__name__)

#: The tags the reminder is wrapped in.  The model is told in the system
#: prompt that the latest one is authoritative.
REMINDER_OPEN = "<system-reminder>"
REMINDER_CLOSE = "</system-reminder>"

#: One prefix per todo status, as the reminder renders it.
_STATUS_MARKERS: dict[TodoStatus, str] = {
    TodoStatus.COMPLETED: "[x]",
    TodoStatus.IN_PROGRESS: "[>]",
    TodoStatus.PENDING: "[ ]",
}


def plan_mode_reminder(*, cleared: bool = False) -> str:
    """The reminder appended while the turn is in PLAN mode.

    *cleared* adds the line that explains why the todo list vanished:
    the list was cleared on the way into planning, and a fresh one
    belongs to the execution phase after approval.
    """
    lines = [
        REMINDER_OPEN,
        "Current mode: PLAN — research only. Do not modify files or run "
        "mutating",
        "commands. Use read/search tools; when you have enough context, call",
        "propose_plan with the complete plan. enter_plan_mode and todo_write "
        "are",
        "unavailable in PLAN.",
    ]
    if cleared:
        lines.append(
            "The previous todo list was cleared for planning; create a new "
            "one after"
        )
        lines.append("the plan is approved.")
    lines.append(REMINDER_CLOSE)
    return "\n".join(lines)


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


def append_reminder(
    messages: Sequence[Message], reminder: str | None,
) -> list[Message]:
    """Return a copy of *messages* with *reminder* appended to the last one.

    The returned list and the touched message are new objects — the
    context buffer must never carry a reminder, so the caller sends this
    list to the provider and leaves ``ctx.messages`` alone.

    A ``tool`` message gets the reminder appended to its last
    ``tool_result`` block; a ``user`` message gets a new content block,
    which the provider concatenates after the user's text.  Appending
    (never prepending) keeps the message's own text as its prefix, which
    is what the dummy provider's exact-match dispatch expects.  A
    ``None`` reminder, an empty list, or a last message that can carry
    neither (an ``assistant``/``system`` — unreachable before a request)
    leaves the copy unchanged.
    """
    result = list(messages)
    if reminder is None or not result:
        return result

    last = result[-1]

    if last.role == "tool":
        for index in range(len(last.blocks) - 1, -1, -1):
            block = last.blocks[index]
            if block.type != "tool_result":
                continue
            blocks = list(last.blocks)
            blocks[index] = replace(
                block,
                tool_result_content=(
                    f"{block.tool_result_content or ''}\n\n{reminder}"
                ),
            )
            result[-1] = replace(last, blocks=blocks)
            return result
        logger.warning(
            "Cannot attach a reminder: the last tool message has no "
            "tool_result block."
        )
        return result

    if last.role == "user":
        result[-1] = replace(
            last,
            blocks=[
                *last.blocks,
                MessageBlock.content_block(f"\n\n{reminder}"),
            ],
        )
        return result

    logger.warning(
        "Cannot attach a reminder to a %s message; leaving the request "
        "unchanged.", last.role,
    )
    return result

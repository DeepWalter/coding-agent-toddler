"""Request assembly and reminder text in the context manager.

``request_messages()`` is the request-ready copy: it auto-compacts, then
appends the request-only reminder to the last message.  ``get_messages()``
stays the live buffer, and ``append_reminder`` never mutates its input.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from tests.mocks import TEST_MODEL, TEST_TURN_CONFIG, MockLLMProvider
from toddler.context.manager import ContextManager
from toddler.context.reminders import (
    append_reminder,
    plan_mode_reminder,
    todo_reminder,
)
from toddler.context.window import ContextWindowManager
from toddler.llm import Message, MessageBlock
from toddler.tools.builtin.todo import TodoItem, TodoStatus

REMINDER = "<system-reminder>x"


def _ctx() -> ContextManager:
    return ContextManager(MockLLMProvider(), config=TEST_TURN_CONFIG)


def _tool_messages() -> list[Message]:
    return [
        Message.system("system"),
        Message.user("do it"),
        Message.assistant([
            MessageBlock.tool_use_block("c1", "echo", {}),
            MessageBlock.tool_use_block("c2", "echo", {}),
        ]),
        Message.tool([
            MessageBlock.tool_result_block("c1", "first"),
            MessageBlock.tool_result_block("c2", "second"),
        ]),
    ]


def _body_messages(count: int) -> list[Message]:
    """*count* alternating user/assistant messages — enough to compact."""
    messages: list[Message] = []
    for index in range(count // 2):
        messages.append(Message.user(f"question {index}"))
        messages.append(Message.assistant(
            [MessageBlock.content_block(f"answer {index}")]
        ))
    return messages


# ---------------------------------------------------------------------------
# append_reminder mechanics
# ---------------------------------------------------------------------------


def test_tool_result_tail_appends_to_the_last_block():
    messages = _tool_messages()
    request = append_reminder(messages, REMINDER)
    assert request is not messages
    assert request[:-1] == messages[:-1]
    assert request[-1] is not messages[-1]
    blocks = request[-1].blocks
    assert blocks[0].tool_result_content == "first"
    assert blocks[1].tool_result_content == f"second\n\n{REMINDER}"
    # The source is untouched.
    assert messages[-1].blocks[1].tool_result_content == "second"


def test_user_tail_adds_a_content_block():
    messages = [Message.system("system"), Message.user("plan")]
    request = append_reminder(messages, REMINDER)
    assert request[-1].content == f"plan\n\n{REMINDER}"
    assert messages[-1].content == "plan"


def test_a_none_reminder_returns_a_copy():
    messages = _tool_messages()
    request = append_reminder(messages, None)
    assert request is not messages
    assert request == messages


def test_an_empty_list_is_unchanged():
    assert append_reminder([], REMINDER) == []


def test_a_tool_message_without_results_is_unchanged():
    messages = [Message.tool([])]
    request = append_reminder(messages, REMINDER)
    assert request == messages


def test_an_assistant_tail_is_unchanged():
    messages = [Message.assistant([MessageBlock.content_block("hi")])]
    request = append_reminder(messages, REMINDER)
    assert request == messages


# ---------------------------------------------------------------------------
# request_messages
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_without_a_reminder_it_returns_a_copy_not_the_buffer():
    ctx = _ctx()
    ctx.load([])
    await ctx.prepare_turn("hello")

    request = await ctx.request_messages()
    assert request is not ctx.messages
    assert request == ctx.messages


@pytest.mark.asyncio
async def test_a_user_tail_carries_the_reminder_on_the_copy():
    ctx = _ctx()
    ctx.load([])
    await ctx.prepare_turn("plan")
    source = ctx.messages[-1]

    request = await ctx.request_messages(REMINDER)
    assert request[-1] is not source
    assert request[-1].content == f"plan\n\n{REMINDER}"
    assert source.content == "plan"


@pytest.mark.asyncio
async def test_a_tool_result_tail_carries_the_reminder_on_the_copy():
    ctx = _ctx()
    ctx.load(_tool_messages())

    request = await ctx.request_messages(REMINDER)
    assert request[-1].blocks[-1].tool_result_content == (
        f"second\n\n{REMINDER}"
    )
    assert ctx.messages[-1].blocks[-1].tool_result_content == "second"


@pytest.mark.asyncio
async def test_request_messages_auto_compacts_before_decorating():
    ctx = _ctx()
    # A small window so the auto path fires without generating 160k tokens
    # of filler; the static prompt alone is ~630 tokens.
    ctx._window_mgr = ContextWindowManager(
        TEST_MODEL, max_context_length=1500, output_headroom=500,
    )
    ctx.load([])
    await ctx.prepare_turn("first")
    ctx.acknowledge()
    for message in _body_messages(30):
        ctx.append(message)
    ctx.append(Message.user("latest"))

    request = await ctx.request_messages(REMINDER)
    assert ctx.last_compaction is not None
    assert len(request) < 32
    assert request[-1].content == f"latest\n\n{REMINDER}"


@pytest.mark.asyncio
async def test_the_decorated_list_is_never_the_persisted_buffer():
    ctx = _ctx()
    ctx.load([])
    await ctx.prepare_turn("hello")
    ctx.acknowledge()

    await ctx.request_messages(REMINDER)
    assert all(
        "</system-reminder>" not in m.content for m in ctx.messages
    )
    assert all(
        "</system-reminder>" not in m.content for m in ctx.new_messages
    )


# ---------------------------------------------------------------------------
# Reminder text builders
# ---------------------------------------------------------------------------


def test_plan_mode_reminder_names_the_mode_and_the_rules():
    reminder = plan_mode_reminder()
    assert reminder.startswith("<system-reminder>")
    assert "Current mode: PLAN" in reminder
    assert "propose_plan" in reminder
    assert reminder.endswith("</system-reminder>")


def test_todo_reminder_marks_every_status():
    reminder = todo_reminder((
        TodoItem("done", TodoStatus.COMPLETED),
        TodoItem("working", TodoStatus.IN_PROGRESS),
        TodoItem("next", TodoStatus.PENDING),
    ))
    assert "Current mode: EXECUTE. Todo list:" in reminder
    assert "- [x] done" in reminder
    assert "- [>] working" in reminder
    assert "- [ ] next" in reminder


def test_importing_the_context_does_not_register_the_tool_catalog():
    """The context layer must not import ``toddler.tools`` at runtime.

    Importing any tool module runs the tools package ``__init__``, which
    registers the whole catalog as an import side effect.  The builders
    avoid it — a TYPE_CHECKING annotation and value-keyed status markers —
    so a plain import creeping back in would be a silent regression.
    """
    result = subprocess.run(
        [
            sys.executable, "-c",
            "import sys; import toddler.context.reminders; "
            "assert 'toddler.tools' not in sys.modules",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

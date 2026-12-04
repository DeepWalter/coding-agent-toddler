"""Static system-prompt handling for the context manager.

The prompt is built once per conversation and never rebuilt for a mode
change or for compaction: one section documents both modes at once, so
moving between them does not invalidate the provider's prefix cache.  The
live mode and todo list travel as a request-only tail reminder instead.
"""

from __future__ import annotations

import pytest

from tests.mocks import TEST_TURN_CONFIG, MockLLMProvider
from toddler.context.builder import SystemPromptBuilder
from toddler.context.manager import ContextManager
from toddler.llm import Message, MessageBlock


def _ctx() -> ContextManager:
    return ContextManager(MockLLMProvider(), config=TEST_TURN_CONFIG)


def test_the_prompt_documents_both_modes_and_the_tool_table():
    prompt = SystemPromptBuilder().build()
    assert "## Operating Modes" in prompt
    assert "### EXECUTE" in prompt
    assert "### PLAN (Research)" in prompt
    assert "### Tool availability by mode" in prompt
    assert "EXECUTE only: enter_plan_mode" in prompt
    assert "PLAN only: propose_plan" in prompt


def test_builds_are_byte_identical():
    builder = SystemPromptBuilder()
    assert builder.build() == builder.build()
    assert builder.build(prior_conversation_summaries=["old"]) == (
        builder.build(prior_conversation_summaries=["old"])
    )


def test_there_is_no_mode_api():
    assert not hasattr(SystemPromptBuilder, "mode_instructions")
    assert not hasattr(SystemPromptBuilder, "compact_mode_instructions")
    assert not hasattr(SystemPromptBuilder, "build_compact")
    assert not hasattr(_ctx(), "set_mode")


@pytest.mark.asyncio
async def test_the_prompt_is_built_once_per_conversation():
    ctx = _ctx()
    ctx.load([])
    await ctx.prepare_turn("one")
    system = ctx.messages[0]
    await ctx.prepare_turn("two")
    assert ctx.messages[0] is system
    assert [m.content for m in ctx.messages[1:]] == ["one", "two"]


@pytest.mark.asyncio
async def test_reload_rebuilds_the_stale_stored_prompt():
    ctx = _ctx()
    ctx.load([Message.system("stale prompt"), Message.user("old")])
    await ctx.prepare_turn("new")
    assert ctx.messages[0].role == "system"
    assert ctx.messages[0].content != "stale prompt"
    assert "## Operating Modes" in ctx.messages[0].content
    assert [m.content for m in ctx.messages[1:]] == ["old", "new"]


def _body_messages(count: int) -> list[Message]:
    """*count* alternating user/assistant messages — enough to compact."""
    messages: list[Message] = []
    for index in range(count // 2):
        messages.append(Message.user(f"question {index}"))
        messages.append(Message.assistant(
            [MessageBlock.content_block(f"answer {index}")]
        ))
    return messages


@pytest.mark.asyncio
async def test_compaction_keeps_the_system_prompt_unchanged():
    ctx = _ctx()
    ctx.load([])
    await ctx.prepare_turn("first")
    system = ctx.messages[0]
    ctx.acknowledge()

    for message in _body_messages(30):
        ctx.append(message)

    result = await ctx.compact()
    assert result is not None
    # The leading prompt survives byte-identically — compaction only
    # folds the message body behind it.
    assert ctx.messages[0].content == system.content
    assert len(ctx.messages) < 32


@pytest.mark.asyncio
async def test_compaction_refreshes_a_stale_stored_prompt():
    """A reloaded conversation compacted before its first turn builds the
    real prompt rather than carrying the stored one into a request."""
    ctx = _ctx()
    ctx.load([Message.system("stale prompt"), *_body_messages(30)])
    result = await ctx.compact()
    assert result is not None
    assert ctx.messages[0].content != "stale prompt"
    assert "## Operating Modes" in ctx.messages[0].content

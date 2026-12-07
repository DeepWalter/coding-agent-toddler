"""ContextManager — pure in-memory message buffer for LLM conversations.

Provides a single-responsibility message buffer that prepares messages for
LLM API requests.  It knows nothing about storage, sessions, or persistence
— those concerns belong to the session layer (:class:`SessionManager`).

Wires together three sub-components:

- :class:`SystemPromptBuilder` — assembles layered system prompts
- :class:`ContextWindowManager` — token counting and compaction/truncation triggers
- :class:`ConversationCompactor` — LLM-powered summarisation of old turns
"""  # noqa: E501

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from toddler.config.models import TurnConfig
from toddler.context.builder import SystemPromptBuilder
from toddler.context.reminders import append_reminder
from toddler.context.summarizer import ConversationCompactor
from toddler.context.window import ContextWindowManager
from toddler.llm import BaseLLMProvider, Message, MessageBlock, TokenUsage

logger = logging.getLogger(__name__)

#: The result a cancelled turn's repair answers a dangling tool call with.
#: Shared with the session layer, which reports the same text on the live
#: stream — a cancelled card must read the same before and after a reload.
CANCELLED_TOOL_RESULT = (
    "The tool call was cancelled by the user before it could run."
)


# ======================================================================
# Result dataclasses
# ======================================================================


@dataclass
class CompactionResult:
    """Metadata returned after a successful compaction.

    Attributes
    ----------
    summary:
        The extracted compaction summary text (the ``[Compacted history...]``
        content).
    messages_before:
        Total message count before compaction.
    messages_after:
        Total message count after compaction.
    token_count_before:
        Token count before compaction.
    token_count_after:
        Token count after compaction.
    """

    summary: str
    messages_before: int
    messages_after: int
    token_count_before: int = 0
    token_count_after: int = 0


# ======================================================================
# ContextManager
# ======================================================================


class ContextManager:
    """Pure in-memory message buffer for LLM conversations.

    A single instance lives for the lifetime of the REPL.  It owns the
    shared sub-components (SystemPromptBuilder, ContextWindowManager,
    ConversationCompactor) — building them internally from the raw
    ingredients — and is reset between conversations via :meth:`load`.

    Holds messages across turns — the session layer is responsible for
    loading initial messages and persisting new ones.  The context tracks
    a *baseline count* so the session layer can discover what's new
    (``new_message_count``) and call :meth:`acknowledge` after persisting.

    Wires together the three context-management sub-components so
    AgentLoop only deals with ONE object.
    """

    def __init__(
        self,
        llm_provider: BaseLLMProvider,
        *,
        config: TurnConfig,
        project_root: Path | None = None,
        memory_dir: Path | None = None,
    ) -> None:
        # Build sub-components internally from raw ingredients.  The model
        # config comes from the caller (the session owns the selection), so
        # the tokenizer and the window cannot be sniffed off the provider,
        # which no longer has a model.
        self._prompt_builder = SystemPromptBuilder(
            project_root=project_root,
            memory_dir=memory_dir,
        )
        self._config = config
        self._window_mgr = self._build_window(config)
        self._compactor = ConversationCompactor(llm_provider)

        # Message buffer state — reset on each load().
        self._messages: list[Message] = []
        self._baseline_count: int = 0
        self._has_compacted: bool = False

        # Most-recent compaction result (cleared on load).
        self._last_compaction: CompactionResult | None = None

        # Whether the leading system message has to be (re)built before
        # the next request.  The prompt is static for the life of a
        # conversation — rebuilding it for a mode change or compaction
        # would invalidate the provider's whole prefix cache — so this is
        # set only at load (the stored prompt may be stale) and cleared
        # once a build has replaced it.
        self._prompt_stale: bool = True

        # Cross-conversation context — set by the session layer before
        # the first prepare_turn() of a turn, consumed by prepare_turn().
        self._prior_titles: list[str] | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def load(self, messages: list[Message]) -> None:
        """Replace the buffer with pre-loaded *messages*.

        Called by the session layer after loading messages from storage
        (including any synthetic compaction-summary message).  Resets
        compaction state and sets the baseline to ``len(messages)`` so
        that :meth:`new_message_count` starts at zero.
        """
        self._messages = list(messages)
        self._baseline_count = len(messages)
        self._has_compacted = False
        self._last_compaction = None
        # The stored prompt may predate the static-prompt design (or a
        # project-map change); force a rebuild on the next turn rather
        # than sending bytes no build produced.
        self._prompt_stale = True
        self._window_mgr.reset_baseline()

    def set_cross_conversation_context(
        self, prior_titles: list[str] | None,
    ) -> None:
        """Set prior conversation titles for the next system prompt build.

        Called by the session layer once per turn before
        :meth:`prepare_turn`.  The value is consumed (cleared to *None*)
        when the system prompt is built on the first turn of a
        conversation.
        """
        self._prior_titles = prior_titles

    # ------------------------------------------------------------------
    # Token tracking
    # ------------------------------------------------------------------

    def record_usage(self, usage: TokenUsage) -> None:
        """Feed API-reported token counts back into the window manager.

        Must be called AFTER the assistant message is appended so that
        ``usage.total`` covers every message currently in the buffer.
        """
        if usage.total > 0:
            self._window_mgr.set_baseline(
                total_tokens=usage.total,
                message_count=len(self._messages),
            )

    def count_tokens(self) -> int:
        """Return the current token count of the in-memory buffer.

        Uses the window manager's baseline + tiktoken delta — exact for the
        persisted message list when the baseline was seeded from storage.
        """
        return self._window_mgr.count_tokens(self._messages)

    @property
    def usage_ratio(self) -> float:
        """Current context usage as a fraction of the effective limit (0.0–1.0+)."""  # noqa: E501
        return self._window_mgr.usage_ratio(self._messages)

    @property
    def config(self) -> TurnConfig:
        """The model config the tokenizer and context window are keyed to."""
        return self._config

    @property
    def model(self) -> str:
        """The model spec the tokenizer and context window are keyed to.

        The session layer compares this against a conversation's stored
        token baseline: a count is only reusable when it was produced by
        the encoding this key names.
        """
        return self._config.spec

    def set_config(self, config: TurnConfig) -> None:
        """Re-key the window to *config*, dropping the token baseline.

        A fresh window manager is exactly "re-key with the baseline
        dropped".  The messages and the compaction bookkeeping
        (``_has_compacted``, ``_last_compaction``, the persistence
        baseline) all stay, because ``save()`` still has to persist them —
        routing this through :meth:`load` would reset them instead.
        """
        self._config = config
        self._window_mgr = self._build_window(config)

    def set_token_baseline(
        self, *, total_tokens: int, message_count: int,
    ) -> None:
        """Seed the window-manager baseline from persisted conversation data.

        Called by the session layer immediately after :meth:`load` when the
        stored ``total_tokens`` is usable (nonzero and the model matches),
        so the first ``count_tokens`` call doesn't need a full tiktoken
        estimate.
        """
        self._window_mgr.set_baseline(
            total_tokens=total_tokens, message_count=message_count,
        )

    # ------------------------------------------------------------------
    # Turn preparation
    # ------------------------------------------------------------------

    async def prepare_turn(self, user_input: str) -> None:
        """Prepare the message list for a new agent turn.

        The system prompt is built once per conversation and then kept
        byte-identical: there is no mode parameter, and the session never
        asks for a rebuild between turns.  The live mode and todo list
        reach the model as a request-only reminder on the last message
        (see :mod:`toddler.context.reminders`), which leaves the cached
        prefix untouched.

        On the first turn (empty buffer): builds the system prompt (with
        cross-conversation summaries from
        :meth:`set_cross_conversation_context`), then appends *user_input*.
        A buffer loaded from storage rebuilds its prompt once, on the
        first turn after the load, because the stored copy may be stale.

        After this returns, :attr:`messages` is ready for LLM calls and
        :meth:`append` can be used to add assistant/tool messages.
        """
        if not self._messages:
            # Fresh conversation — build system prompt from scratch.
            self._messages = [Message.system(self._build_prompt())]
        elif self._prompt_stale:
            # A buffer loaded from storage carries a prompt no build of
            # this process produced.  Replace it once.
            self._replace_system_messages(self._build_prompt())

        self._messages.append(Message.user(user_input))

    def _build_prompt(self) -> str:
        """Build the conversation's static system prompt, clearing the
        stale flag."""
        text = self._prompt_builder.build(
            prior_conversation_summaries=self._prior_titles,
        )
        self._prompt_stale = False
        return text

    # ------------------------------------------------------------------
    # Context window management
    # ------------------------------------------------------------------

    async def _auto_compact(self) -> CompactionResult | None:
        """Check token usage and trigger compaction or truncation if needed.

        Called internally before each turn.  Returns a
        :class:`CompactionResult` if compaction occurred (the session
        layer uses this to persist ``compacted_summary`` /
        ``compacted_at_seq``), or ``None`` if no compaction was needed.
        """
        token_count = self._window_mgr.count_tokens(self._messages)
        logger.info(
            f"Context: {self._window_mgr.status_line(self._messages)}"
        )

        result = None
        if self._window_mgr.should_compact(self._messages):
            logger.warning(
                f"Compaction triggered. "
                f"Compacting {len(self._messages)} messages..."
            )
            result = await self.compact()
        if result is not None:
            return result

        # --- truncation (emergency brake) ---
        if self._window_mgr.should_truncate(self._messages):
            before = token_count
            truncated = self._window_mgr.truncate(self._messages)
            after = self._window_mgr.count_tokens(truncated)
            self._messages.clear()
            self._messages.extend(truncated)
            self._baseline_count = len(self._messages)
            self._window_mgr.reset_baseline()
            logger.error(
                f"EMERGENCY TRUNCATION: {before:,} → {after:,} tokens."
            )

        return None

    async def compact(self) -> CompactionResult | None:
        """Summarise older messages and fold the buffer when a summary is
        produced.

        Runs the compaction routine directly, without regard to the
        auto-compaction token threshold — callers decide when it is
        warranted (the auto path gates on usage in
        :meth:`_auto_compact`; manual compaction arrives through the
        session layer's ``compact_context``).  Summarises everything
        older than the compactor's keep-recent window and, when a
        summary was actually produced, replaces the message body in
        place (baseline reset) and records a
        :class:`CompactionResult`.  The leading system prompt is left
        byte-identical: swapping it would invalidate the provider's
        prefix cache for the retained messages behind it.

        Returns *None* — leaving the buffer untouched — when the
        conversation was too short to summarise or the summarisation
        failed / produced empty output.  The compactor never mutates
        its input and returns the identical list object on every skip
        path, so the identity check below reliably detects a no-op.
        """
        try:
            compacted = await self._compactor.compact(
                self._messages, model=self._config.model,
            )

            # Nothing was summarised (short conversation or LLM failure /
            # empty output) — do not record an empty compaction or swap
            # in the compact system prompt for nothing.
            if compacted is self._messages:
                return None
            summary = self._extract_summary(compacted)
            if not summary:
                return None

            # Everything fallible happens before the buffer swap below,
            # so an exception (or interrupt) here leaves the original
            # messages untouched and the except clause can honour its
            # "continuing with original messages" promise.
            before = self._window_mgr.count_tokens(self._messages)
            after = self._window_mgr.count_tokens(compacted)

            # A conversation reloaded and compacted before its first turn
            # still carries a stored prompt.  Build the real one now — the
            # only case in which compaction touches the system message; an
            # established prompt is kept byte-identical.
            refreshed_prompt = (
                self._build_prompt() if self._prompt_stale else None
            )

            result = CompactionResult(
                summary=summary,
                messages_before=len(self._messages),
                messages_after=len(compacted),
                token_count_before=before,
                token_count_after=after,
            )

            # Apply compaction in-place.
            self._messages.clear()
            self._messages.extend(compacted)
            if refreshed_prompt is not None:
                self._replace_system_messages(refreshed_prompt)

            # Reset baseline — the compacted list is now the canonical
            # buffer, and new_messages / new_message_count should only
            # reflect additions made after this point.
            self._baseline_count = len(self._messages)
            self._window_mgr.reset_baseline()

            self._has_compacted = True
            self._last_compaction = result
            logger.warning(
                f"Compaction complete: {before:,} → {after:,} tokens "
                f"({len(compacted)} messages)."
            )
            return result

        except Exception:
            logger.exception(
                "Compaction failed — continuing with original messages."
            )
            return None

    # ------------------------------------------------------------------
    # Compaction metadata
    # ------------------------------------------------------------------

    @property
    def last_compaction(self) -> CompactionResult | None:
        """The most recent compaction result, or *None*.

        The session layer reads this after each turn to persist
        ``compacted_summary`` and ``compacted_at_seq`` on the conversation
        row.
        """
        return self._last_compaction

    def clear_compaction_result(self) -> None:
        """Clear the stored compaction result.

        Called by the session layer after it has persisted the compaction
        metadata, so the same compaction isn't applied twice.
        """
        self._last_compaction = None

    # ------------------------------------------------------------------
    # Direct access
    # ------------------------------------------------------------------

    @property
    def messages(self) -> list[Message]:
        """The active message list (read-only access, no auto-compaction).

        For LLM calls, use :meth:`get_messages` instead — it auto-compacts
        before returning the list.
        """
        return self._messages

    async def get_messages(self) -> list[Message]:
        """Return the live message buffer, auto-compacting if needed.

        Call this before each LLM API call to ensure the context fits
        within the model's window.  The returned list is the same mutable
        object as :attr:`messages` — mutations affect the buffer.  For a
        request-ready copy that may carry a reminder, use
        :meth:`request_messages` instead.
        """
        await self._auto_compact()
        return self._messages

    async def request_messages(
        self, reminder: str | None = None,
    ) -> list[Message]:
        """Return a request-ready copy of the buffer.

        Auto-compacts first, then decorates the last message with
        *reminder* — the request-only ``<system-reminder>`` carrying the
        live mode and todo list.  The buffer is never mutated: this is
        the list to send, not the list to persist.

        The reminder is passed in as text rather than read from any
        agent state, so this layer stays mode- and todo-agnostic.  A
        caller that wants no reminder — a specialized agent with its own
        system prompt, say — omits it.
        """
        await self._auto_compact()
        return append_reminder(self._messages, reminder)

    @property
    def has_compacted(self) -> bool:
        """Whether compaction has occurred since the last :meth:`load`."""
        return self._has_compacted

    def append(self, msg: Message) -> None:
        """Append a message in-memory (for tool results, feedback, etc.)."""
        self._messages.append(msg)

    # ------------------------------------------------------------------
    # Persistence coordination
    # ------------------------------------------------------------------

    @property
    def new_message_count(self) -> int:
        """Number of messages added since the last :meth:`load` or
        :meth:`acknowledge`.  The session layer uses this to discover
        what needs persisting."""
        return max(0, len(self._messages) - self._baseline_count)

    @property
    def new_messages(self) -> list[Message]:
        """Messages added since the last :meth:`load` or
        :meth:`acknowledge`.  The session layer persists these and then
        calls :meth:`acknowledge`."""
        return self._messages[self._baseline_count:]

    def acknowledge(self) -> None:
        """Mark all current messages as baseline.

        Called by the session layer after persisting new messages.
        After this, :attr:`new_message_count` returns 0 until more
        messages are appended.
        """
        self._baseline_count = len(self._messages)

    def mark_turn_cancelled(self) -> list[MessageBlock]:
        """Repair the in-memory context after a cancelled turn.

        The accumulated messages stay — the next turn continues from
        them — but a cancel can leave assistant ``tool_use`` blocks
        with no matching ``tool_result`` (a paused approval, or a
        stream cut short mid-tool-call), which some providers reject.
        Answer each dangling tool call with a ``tool_result`` marked as
        an error saying the user cancelled it, then append a marker
        message so the model knows the previous turn was cut short, not
        finished.  Both are persisted immediately by the session
        layer's ``cancel_turn()`` — they survive a restart, not just
        the next turn's ``save()``.

        Returns the dangling ``tool_use`` blocks it answered (empty when
        none was), so the caller can put the same cancelled results on a
        live stream that a reloaded transcript replays.
        A call whose result was already persisted — the turn was
        cancelled after it ran but before its batch finished — is left
        alone and not reported: only the calls that never returned are
        recorded as cancelled.
        """
        dangling = self._dangling_tool_uses()
        if dangling:
            self._messages.append(Message.tool([
                MessageBlock.tool_result_block(
                    b.tool_id or "",
                    CANCELLED_TOOL_RESULT,
                    is_error=True,
                )
                for b in dangling
            ]))
        self._messages.append(Message.user(
            "[The previous turn was cancelled by the user.]"
        ))
        return dangling

    def _dangling_tool_uses(self) -> list[MessageBlock]:
        """The ``tool_use`` blocks of the last tool-calling assistant
        message that no later ``tool_result`` answers.

        A cancel can land mid-batch, after some calls of one assistant
        message have run and their results were appended: those are
        answered already, and only the rest are dangling.  A message
        with no tool calls — the usual text reply — leaves nothing to
        answer.
        """
        for index in range(len(self._messages) - 1, -1, -1):
            msg = self._messages[index]
            if msg.role == "user":
                # Reached the turn's own input with no assistant reply
                # between: nothing was requested.
                return []
            if msg.role != "assistant":
                continue
            uses = [
                b for b in msg.blocks
                if b.type == "tool_use" and b.tool_id
            ]
            if not uses:
                return []
            answered = {
                b.tool_id
                for later in self._messages[index + 1:]
                if later.role == "tool"
                for b in later.blocks
                if b.type == "tool_result" and b.tool_id
            }
            return [b for b in uses if b.tool_id not in answered]
        return []

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _build_window(config: TurnConfig) -> ContextWindowManager:
        """Build the window manager for *config*.

        The output headroom is the turn's own output budget: a response is
        written into the same window it was read from, so the room reserved
        for it has to match what the request may actually produce.  The
        *wire* model keys the tokenizer — the spec's notation is local to
        Toddler, and would only have to be stripped again on the way in.
        """
        return ContextWindowManager(
            config.model,
            max_context_length=config.max_context_tokens,
            output_headroom=config.max_completion_tokens,
        )

    @staticmethod
    def _extract_summary(compacted: list[Message]) -> str:
        """Pull the compaction summary text out of the compacted list."""
        for msg in compacted:
            if msg.role == "user" and msg.blocks:
                text = msg.content
                if text.startswith("[Compacted"):
                    return text
        return ""

    def _replace_system_messages(self, new_sys_text: str) -> None:
        """Replace leading system message(s) with a single new one."""
        cut = 0
        for i, m in enumerate(self._messages):
            if m.role == "system":
                cut = i + 1
            else:
                break
        new_sys = Message.system(new_sys_text)
        self._messages[:cut] = [new_sys]

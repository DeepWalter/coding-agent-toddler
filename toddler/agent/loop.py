"""Core agent loop — the tool-calling orchestration engine.

Supports both streaming and non-streaming modes via
:class:`~toddler.agent.handler.BaseHandler` implementations — use
:func:`~toddler.agent.handler.create_handler` to get the right handler
for the current mode.  The loop yields :class:`AgentEvent` objects as
they arrive (real-time in streaming mode, or batched from the full
response in non-streaming mode).

The loop receives a single :class:`~toddler.context.manager.ContextManager`
instance that handles system prompt assembly, context window tracking,
and compaction — keeping the orchestration layer clean.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from toddler.agent.events import (
    AgentCancelled,
    AgentEvent,
    AgentFinished,
    AgentPaused,
    ConversationTitle,
    RecoverableAgentError,
    TodoUpdate,
    ToolCallEnd,
    ToolCallStart,
)
from toddler.agent.handler import create_handler
from toddler.agent.state import AgentState
from toddler.agent.stop_conditions import StopConditionChecker
from toddler.agent.tool_manager import CallEffect, ToolDecision, ToolManager
from toddler.config.models import TurnConfig
from toddler.llm import Message, MessageBlock, TokenUsage
from toddler.tools.base import AgentMode, ToolCall, ToolResult
from toddler.tools.policy import Decision, PermissionMode
from toddler.tools.prompts import (
    DEFAULT_SINGLE_CHOICES,
    AnswerVerdict,
    ChoiceLevel,
    ChoiceType,
    PromptAnswer,
    PromptChoice,
    PromptChoices,
    Question,
)
from toddler.tools.todo import TodoItem

if TYPE_CHECKING:
    from toddler.agent.handler import BaseHandler
    from toddler.config.settings import Settings
    from toddler.context.manager import ContextManager
    from toddler.llm.base import BaseLLMProvider

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _extract_tool_calls(msg: Message) -> list[ToolCall]:
    """Pull every ``tool_use`` block out of *msg* as :class:`ToolCall`."""
    calls: list[ToolCall] = []
    for block in msg.blocks:
        if block.type == "tool_use":
            calls.append(
                ToolCall(
                    tool_id=block.tool_id or "",
                    tool_name=block.tool_name or "",
                    parameters=block.tool_input or {},
                )
            )
    return calls


# ---------------------------------------------------------------------------
# AgentLoop
# ---------------------------------------------------------------------------


class _PendingApproval:
    """The answer channel for one paused call.

    Created when the pause is yielded and consumed by the call it paused,
    so an answer cannot outlive the question: a call that finds no
    channel here was never paused for, and says so rather than waiting on
    a channel that is not its own — or, worse, reading one left answered
    by the call before it.

    A ``SINGLE`` pause waits for one answer and a ``QUESTION`` pause for
    an answer per question.  The choices ride along so
    :meth:`AgentLoop.answer_tool_call` can validate those answers against
    the pause without trusting the caller, and the verdict that accepted
    them is recorded with them, so the waiting call acts on the same
    meaning instead of computing it again.  One-shot: once settled, a
    later answer lands nowhere.
    """

    def __init__(
        self,
        tool_id: str = "",
        choices: PromptChoices = DEFAULT_SINGLE_CHOICES,
    ) -> None:
        self.tool_id = tool_id
        self.choices = choices
        self.event = asyncio.Event()
        self.answers: list[PromptAnswer] | None = None
        self.meaning: AnswerVerdict | None = None
        self.declined = False

    @property
    def questions(self) -> tuple[Question, ...] | None:
        """The questions, when this is a question pause; else ``None``."""
        if self.choices.type is ChoiceType.QUESTION:
            return self.choices.data  # type: ignore[return-value]
        return None

    @property
    def chosen_row(self) -> PromptChoice | None:
        """The row the answer selected, for a single-choice pause."""
        if self.choices.type is not ChoiceType.SINGLE or not self.answers:
            return None
        rows = self.choices.data
        index = self.answers[0].choice
        if 0 <= index < len(rows):
            return rows[index]  # type: ignore[return-value]
        return None

    @property
    def settled(self) -> bool:
        """Whether answers or a decline are recorded."""
        return self.declined or self.answers is not None

    def settle(
        self,
        *,
        declined: bool = False,
        answers: list[PromptAnswer] | None = None,
        meaning: AnswerVerdict | None = None,
    ) -> None:
        """Record the outcome — answers and their verdict, or a decline —
        and release the call it is holding."""
        self.declined = declined
        self.answers = list(answers) if answers is not None else None
        self.meaning = meaning
        self.event.set()


@dataclass
class _BatchOutcome:
    """What one assistant message's tool calls mean for the turn.

    Filled in while the calls run.  A cancellation ends the turn at
    once and names the call that held the pause; an all-denied message
    ends it once the batch is complete.  Any other outcome — an
    execution, a feedback redirect, an answered question, a policy
    refusal — keeps the turn running.
    """

    effects: list[CallEffect] = field(default_factory=list)
    cancelled: bool = False
    cancelled_tool_id: str = ""
    cancelled_tool_name: str = ""

    @property
    def all_denied(self) -> bool:
        """Whether every call in the message was denied by the user."""
        return bool(self.effects) and all(
            effect is CallEffect.DENIED for effect in self.effects
        )


class AgentLoop:
    """Orchestrates the core tool-calling loop.

    Runs as an async generator yielding :class:`AgentEvent` objects.  The
    CLI layer (Phase 5) iterates over these to drive the display.

    The loop owns the turn and the pause: permission gating is done
    *inline* in the loop body so that :class:`AgentPaused` events can be
    yielded naturally — this gate is the only one a call passes.
    :class:`ToolManager` decides what a call means and executes it,
    checkpointing what the decision says mutates.

    Parameters
    ----------
    llm_provider:
        The LLM backend.
    tool_manager:
        The tool boundary: schemas, availability, decisions, call
        prompts, and execution.
    settings:
        Resolved settings (limits, permissions, etc.).
    context:
        :class:`ContextManager` that owns the message buffer, system prompt
        building, token tracking, compaction, and persistence coordination.
    permission_mode:
        The initial gating mode.  The state survives every turn, so this
        is what a conversation starts with — a session switches it on
        behalf of the user through :meth:`set_permission_mode`.
    """

    def __init__(
        self,
        llm_provider: BaseLLMProvider,
        tool_manager: ToolManager,
        settings: Settings,
        *,
        context: ContextManager,
        permission_mode: PermissionMode = PermissionMode.MANUAL,
    ) -> None:
        self._llm = llm_provider
        self._tools = tool_manager
        self._settings = settings

        # Single context object — handles prompt building, window tracking,
        # compaction, and persistence.
        self._ctx = context

        # The agent's runtime state — one object for the conversation's
        # lifetime.  Tools write it; the loop reads it for availability
        # and the request reminder.  Mode and gating persist across runs;
        # todos and the plan-entry count are reset by every run.
        self._state = AgentState(permission_mode=permission_mode)

        # Confirmation/answer gate — the live pause, if any.  See
        # _execute_with_gating for the protocol.  One call at a time; the
        # loop executes tool calls sequentially.
        self._pending: _PendingApproval | None = None

    # ==================================================================
    # Public API
    # ==================================================================

    @property
    def state(self) -> AgentState:
        """The live runtime state (mode, gating, todos, plan entries)."""
        return self._state

    @property
    def mode(self) -> AgentMode:
        """The mode tool calls currently run in."""
        return self._state.mode

    @property
    def permission_mode(self) -> PermissionMode:
        """The live permission gating mode."""
        return self._state.permission_mode

    @property
    def todos(self) -> tuple[TodoItem, ...]:
        """The live todo list."""
        return self._state.todos.items

    def add_observer(
        self, observer: Callable[[AgentState], None],
    ) -> None:
        """Register *observer* to run after every state change."""
        self._state.add_observer(observer)

    def enter_plan(self) -> None:
        """Enter PLAN, pinning gating to MANUAL in the same update."""
        self._state.enter_plan()

    def set_mode(
        self,
        mode: AgentMode,
        *,
        permission_mode: PermissionMode | None = None,
    ) -> None:
        """Apply a manual mode intervention.

        *permission_mode* rides in the same update, so leaving an open
        plan and flipping gating is one change and one notification.
        """
        self._state.update(mode=mode, permission_mode=permission_mode)

    def set_permission_mode(self, mode: PermissionMode) -> None:
        """Apply a manual gating intervention."""
        self._state.permission_mode = mode

    async def run(  # noqa: C901
        self,
        user_input: str,
        *,
        config: TurnConfig,
        max_iterations: int | None = None,
        token_budget: int | None = None,
        stream: bool = False,
        request_title: bool = False,
    ) -> AsyncIterator[AgentEvent]:
        """Run the agent loop for a single user request.

        Parameters
        ----------
        user_input:
            The user's request (plain text).
        config:
            The model and effort every request in this run carries.  A
            parameter rather than provider state, so one run cannot drift
            onto a second model when the selection changes underneath it.
        max_iterations:
            Override the configured max iterations.
        token_budget:
            Hard cap on total tokens consumed across all LLM calls.
        stream:
            When ``True``, uses streaming LLM calls with real-time
            token-by-token output (default ``False`` for backward
            compatibility with tests and non-streaming flows).
        request_title:
            Ask the endpoint to write a conversation title alongside the
            answer.  Kept on across this run's requests until one arrives:
            a tool-call round carries no title, so the answer round after
            it must ask again.  Once received, later requests omit it.

        The run reads and writes the loop's own long-lived
        :class:`AgentState`.  Only the turn-scoped values are reset here:
        the todo list (one empty update when the previous turn left one)
        and the plan-entry counter.  Mode and gating persist — an
        unapproved plan stays open — and a run that starts in PLAN pins
        gating to MANUAL.
        """
        # --- reset the turn-scoped state ---
        if self._state.todos.items:
            self._state.todos.reset()
            yield TodoUpdate(items=())
        self._state.plan_entries = 1 if self._state.is_plan else 0
        if self._state.is_plan:
            self._state.update(permission_mode=PermissionMode.MANUAL)

        # --- build/append to the message list via the context ---
        # The system prompt is static; the live mode and todo state reach
        # the model as a request-only tail reminder (below), not through
        # a prompt rebuild.
        await self._ctx.prepare_turn(user_input)

        max_iter = (
            max_iterations
            if max_iterations is not None
            else self._settings.max_iterations
        )
        stop_checker = StopConditionChecker(
            max_iterations=max_iter,
            token_budget=token_budget,
        )
        handler = create_handler(stream=stream)

        # The conversation title, if asked for, stays armed until the
        # endpoint writes one.  A tool-call response carries no title, so
        # the next request (the answer round) must ask again; once a title
        # arrives, the remaining requests in the run omit it.
        title_pending = request_title

        # --- main loop ---
        while True:
            # -- check iteration / token limits ---
            stop_reason = stop_checker.increment()
            if stop_reason is not None:
                yield AgentFinished(reason=stop_reason.message, usage=None)
                return

            # -- call LLM (context auto-compacts before returning messages) ---
            # The registry never changes during a conversation, so these
            # schemas serialize to the same bytes on every request — the
            # stability is what keeps the provider's prefix cache warm.
            tools = self._tools.to_api_schemas()

            # The context builds the request envelope: it compacts first,
            # then appends the live mode/todo reminder to a copy of the
            # last message.  The buffer itself never holds a reminder.
            request_messages = await self._ctx.request_messages(
                self._state.request_reminder(),
            )
            logger.debug(
                f"Iteration {stop_checker.iteration} — "
                f"calling LLM with {len(request_messages)} messages "
                f"(stream={stream})"
            )

            llm_result: dict[str, Message | None | str | TokenUsage] = {}
            try:
                async for event in self._call_llm(
                    request_messages, tools, config=config, stream=stream,
                    handler=handler, llm_result=llm_result,
                    request_title=title_pending,
                ):
                    if isinstance(event, ConversationTitle):
                        title_pending = False
                    yield event
            except asyncio.CancelledError:
                # A cancel mid-stream leaves the model's partial output
                # only in the handler's accumulators.  Append it (text
                # plus any tool calls already started) so the next turn
                # can continue from where the model left off — the
                # session layer's cancel repair then answers any
                # dangling tool calls and appends the marker.
                partial = handler.get_partial_content()
                if partial:
                    self._ctx.append(Message.assistant(partial))
                raise

            assistant_msg = llm_result["assistant_msg"]
            stop_reason = llm_result["stop_reason"]
            usage = llm_result["usage"]

            # If the LLM call itself failed fatally, assistant_msg will be
            # None and we should stop.
            if assistant_msg is None:
                yield AgentFinished(
                    reason=f"LLM error: {stop_reason or 'unknown'}",
                    usage=usage,
                )
                return

            stop_checker.add_tokens(usage)

            # Append every non-empty assistant response to the conversation
            # history so that tool-call/tool-result pairs are always persisted
            # (the session manager no longer reconstructs this from events).
            # Skip empty messages — they can occur on streaming errors where
            # the handler assembled no text and no tool calls.
            if assistant_msg.blocks:
                self._ctx.append(assistant_msg)

            # Feed API-reported token counts back into the context so
            # subsequent count_tokens() calls only estimate the delta.
            self._ctx.record_usage(usage)

            # -- handle stop reason ---
            sr = StopConditionChecker.from_llm_stop_reason(stop_reason)
            if sr is not None:
                yield AgentFinished(reason=sr.message, usage=usage)
                return

            # -- tool_use: execute and feed back ---
            if stop_reason == "tool_use":
                tool_calls = _extract_tool_calls(assistant_msg)

                if not tool_calls:
                    logger.warning(
                        "LLM returned stop_reason=tool_use but no tool "
                        "calls found — stopping."
                    )
                    yield AgentFinished(
                        reason="LLM indicated tool use but produced no "
                        "tool calls.",
                        usage=usage,
                    )
                    return

                tool_result_blocks: list[MessageBlock] = []
                batch = _BatchOutcome()
                # aclosing so a turn cancelled while a question waits
                # closes the inner generator now, running its finally and
                # releasing the answer channel — rather than whenever the
                # async-generator finalizer gets around to it.
                try:
                    async with aclosing(self._execute_tool_calls(
                        tool_calls, tool_result_blocks, batch,
                    )) as executions:
                        async for event in executions:
                            yield event
                finally:
                    # The results land even when the turn is cancelled
                    # mid-batch: a call that already ran must not be
                    # recorded as never having run, or the model may
                    # repeat its effect next turn.  The calls that never
                    # finished are answered by the session's cancel
                    # repair.
                    if tool_result_blocks:
                        self._ctx.append(Message.tool(tool_result_blocks))

                # The user cancelled the pause: stop immediately.  The
                # calls after the cancelled one never ran and were
                # answered as such above.
                if batch.cancelled:
                    yield AgentCancelled(
                        tool_id=batch.cancelled_tool_id,
                        tool_name=batch.cancelled_tool_name,
                        usage=usage,
                    )
                    return

                # Every call in the message was denied: the user refused
                # the whole line of action, so the turn ends with the
                # denial results waiting for the next user input.  In a
                # plan turn that denial *is* the plan decision, so the
                # finish says so.
                if batch.all_denied:
                    yield AgentFinished(
                        reason=(
                            "Plan rejected by user."
                            if self._state.is_plan
                            else "All tool calls were denied by the user."
                        ),
                        usage=usage,
                        stopped=True,
                    )
                    return

                if stop_checker.is_exhausted:
                    extra = stop_checker.increment()
                    yield AgentFinished(
                        reason=(
                            extra.message
                            if extra
                            else "Stop condition reached."
                        ),
                        usage=None,
                    )
                    return

                continue

            # -- unexpected stop reason ---
            yield AgentFinished(
                reason=f"Unexpected stop reason: {stop_reason}",
                usage=usage,
            )
            return

    # ==================================================================
    # Confirmation API  (called by external code, e.g. the CLI layer)
    # ==================================================================

    def answer_tool_call(
        self,
        tool_id: str,
        answers: list[PromptAnswer] | None,
    ) -> bool:
        """Answer the pending pause and unblock the loop.

        *answers* is one :class:`PromptAnswer` per choice the pause asks
        about — exactly one for a single gate, one per question for an
        ask-user pause.  ``None`` cancels the pause: nothing it held runs,
        the run of calls ends, and the turn finishes with
        :class:`~toddler.agent.events.AgentCancelled`.  A cancelled
        ask-user pause still answers with its parsed questions in a
        failed result, though the tool itself does not run.

        Returns ``False`` when nothing is waiting, when *tool_id* names a
        different call (a stale or multi-tab answer), when the call has
        already been settled, or when *answers* is not a valid answer to
        this pause — in which case the pause stays open and the caller
        may retry with a corrected payload.  The verdict that accepted
        the answers is recorded with them, so the paused call acts on it
        without classifying them a second time.
        """
        pending = self._pending
        if pending is None:
            return False
        if tool_id and pending.tool_id and pending.tool_id != tool_id:
            return False
        if pending.settled:
            return False
        if answers is None:
            pending.settle(declined=True)
            return True
        meaning = pending.choices.verdict(answers)
        if meaning is AnswerVerdict.INVALID:
            return False
        pending.settle(answers=answers, meaning=meaning)
        return True

    # ==================================================================
    # LLM calling helpers
    # ==================================================================

    async def _call_llm(
        self, messages: list[Message], tools: list[dict], *,
        config: TurnConfig, stream: bool, handler: BaseHandler,
        llm_result: dict, request_title: bool = False,
    ) -> AsyncIterator[AgentEvent]:
        """Call the LLM and yield :class:`AgentEvent` items in real time.

        Delegates response processing to *handler*.  On success,
        *llm_result* is populated via :meth:`handler.get_final_result`;
        on failure the dict is set with ``assistant_msg=None`` and an
        error stop reason.
        """
        handler.clear()
        try:
            response = await self._llm.generate(
                messages,
                tools,
                model=config.model,
                reasoning_effort=config.reasoning_effort,
                max_completion_tokens=config.max_completion_tokens,
                temperature=self._settings.temperature,
                stream=stream,
                request_title=request_title,
            )
            async for event in handler.process(response):
                yield event
            llm_result.update(handler.get_final_result())
        except Exception as exc:
            logger.exception("LLM call failed")
            yield RecoverableAgentError(message=str(exc))
            llm_result["assistant_msg"] = None
            llm_result["stop_reason"] = f"LLM error: {exc}"
            llm_result["usage"] = TokenUsage()

    # ==================================================================
    # Tool execution
    # ==================================================================

    async def _execute_tool_calls(
        self, tool_calls: list[ToolCall],
        tool_result_blocks: list[MessageBlock],
        batch: _BatchOutcome,
    ) -> AsyncIterator[AgentEvent]:
        """Execute *tool_calls* with permission gating, yielding events.

        Yields :class:`ToolCallStart` (input already complete — the call
        left the provider phase whole), :class:`AgentPaused` (an
        approve/deny card or an ask-user prompt), :class:`ToolCallEnd`
        for each call, and a :class:`TodoUpdate` after any call whose
        execution changed the live todo list.  A call the availability
        policy refuses is answered with a failed result before the
        permission gate, so it never pauses.  Appends a
        :class:`MessageBlock` to *tool_result_blocks* for each completed
        call — the caller then feeds them back to the LLM — and records
        each call's effect on *batch* for the caller's stop decision.

        Availability is evaluated per call against the loop's live
        state: an ``enter_plan_mode`` that succeeded earlier in this
        batch has already flipped the mode by the time the calls behind
        it are checked.

        A cancelled pause ends the run of calls: the remaining calls are
        not asked about or executed, but each still gets a
        :class:`ToolCallEnd` and a tool-result block, because the next
        request must answer every ``tool_call_id`` the assistant message
        carried.
        """
        tool_result_blocks.clear()
        batch.effects.clear()

        for index, call in enumerate(tool_calls):
            yield ToolCallStart(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                input=call.parameters,
            )

            # --- availability ---
            # Checked before the permission gate: an unavailable call is
            # refused outright, so it can never grow an approval card the
            # user would be asked to decide.  The refusal is an ordinary
            # failed result — the model reads it and changes course.
            reason = self._tools.unavailable_reason(
                call.tool_name, self._state,
            )
            result: ToolResult
            effect: CallEffect
            if reason is not None:
                result = ToolResult(
                    tool_id=call.tool_id,
                    tool_name=call.tool_name,
                    success=False,
                    output="",
                    error=reason,
                )
                effect = CallEffect.CONTINUE
            else:
                # --- permission gating ---
                # The decision is reached once here and handed to the
                # executor below, so the pause and the execution can never
                # disagree about what was asked — and the tier rides with
                # it, so the executor never classifies the call a second
                # time.
                decision = self._tools.decision_for(call, self._state)

                # --- pause / execute ---
                # Every call reaches the same gate.  A normal ASK yields
                # an approve/deny card; an ask-user call carries its
                # questions on the same prompt and waits for an answer
                # array.  The channel opens before the event is yielded so
                # an answer that arrives immediately has somewhere to
                # land.  A denial never pauses: there is nothing to ask.
                if decision.decision is Decision.ASK:
                    try:
                        # ASK implies the registry has the tool — an
                        # unknown name is allowed straight through to the
                        # executor's error — so the manager builds the
                        # card the user answers from.
                        prompt = self._tools.build_call_prompt(call)
                    except Exception as exc:
                        # Arguments the tool cannot present (an ask_user
                        # call with the wrong shape) never reach the user:
                        # the model gets the error and can retry.
                        result = ToolResult(
                            tool_id=call.tool_id,
                            tool_name=call.tool_name,
                            success=False,
                            output="",
                            error=(
                                f"Invalid {call.tool_name} call: {exc} "
                                "Fix the arguments and call it again."
                            ),
                        )
                        effect = CallEffect.CONTINUE
                    else:
                        pending = _PendingApproval(
                            call.tool_id, prompt.choices,
                        )
                        self._pending = pending
                        try:
                            yield AgentPaused(
                                prompt=prompt,
                                tool_id=call.tool_id,
                            )
                            result, effect = await self._execute_with_gating(
                                call, decision,
                            )
                        finally:
                            # A generator closed at the yield never reaches
                            # _execute_with_gating; release the channel
                            # here.
                            if self._pending is pending:
                                self._pending = None
                else:
                    result, effect = await self._execute_with_gating(
                        call, decision,
                    )

            yield ToolCallEnd(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                input=call.parameters,
                result=result,
            )

            # The todo list reaches the front-end as its own frame: the
            # tool changed the live state, and this is the one place the
            # loop knows the call is done.  ``take_update`` answers only
            # when the content changed, so no duplicate frames.
            todo_update = self._state.todos.take_update()
            if todo_update is not None:
                yield TodoUpdate(items=todo_update)

            # Build tool_result block for the LLM — errors are marked with
            # ``is_error=True`` so the model knows to adapt rather than
            # retry the same failing call.
            output_text = (
                result.output
                if result.success
                else result.error or "Unknown error"
            )
            tool_result_blocks.append(
                MessageBlock.tool_result_block(
                    call.tool_id,
                    output_text,
                    is_error=not result.success,
                    metadata=result.metadata,
                )
            )
            batch.effects.append(effect)

            if effect is not CallEffect.CANCELLED:
                continue

            # The user cancelled this pause: nothing after it runs.  The
            # skipped calls still need results and end events — the
            # assistant message named them, and the streaming front-end
            # already opened a row for each at the provider phase.
            batch.cancelled = True
            batch.cancelled_tool_id = call.tool_id
            batch.cancelled_tool_name = call.tool_name
            for skipped in tool_calls[index + 1:]:
                skipped_error = (
                    "Not executed: the user cancelled the turn."
                )
                skipped_result = ToolResult(
                    tool_id=skipped.tool_id,
                    tool_name=skipped.tool_name,
                    success=False,
                    output="",
                    error=skipped_error,
                )
                yield ToolCallEnd(
                    tool_id=skipped.tool_id,
                    tool_name=skipped.tool_name,
                    input=skipped.parameters,
                    result=skipped_result,
                )
                tool_result_blocks.append(
                    MessageBlock.tool_result_block(
                        skipped.tool_id,
                        skipped_error,
                        is_error=True,
                    )
                )
            return

    # ==================================================================
    # Internal helpers
    # ==================================================================

    async def _execute_with_gating(
        self,
        call: ToolCall,
        decision: ToolDecision,
    ) -> tuple[ToolResult, CallEffect]:
        """Wait for the pause (if any), then let the manager answer.

        For :attr:`Decision.ASK` the caller (the ``run()`` loop body) has
        already opened a :class:`_PendingApproval` and yielded
        :class:`AgentPaused`, so this method blocks on that channel until
        the user answers it.  The settled answer is handed to
        :meth:`ToolManager.execute_gated`, which owns what the decision
        and the answer mean for the call.  The loop keeps the channel: a
        front-end answers on a task of its own, and the loop has usually
        resumed and be waiting here by then — so taking the channel off
        the loop first would drop exactly those answers.

        "Approve and run automatic" is resolved here — the loop is the
        only layer that sees which row was chosen — and injected into the
        granted call as its private ``permission_mode`` argument.  The
        tool applies the switch inside ``execute``, together with its own
        state effects, so one logical change produces one notification.
        Whether it applies before or after its work is the tool's call:
        ``propose_plan`` validates first and applies on success.
        """
        if decision.decision is not Decision.ASK:
            return await self._tools.execute_gated(
                call, state=self._state, decision=decision,
            )

        # The channel the pause opened.  It stays on the loop until the
        # answer has arrived.
        pending = self._pending
        if pending is None:
            # Only reachable if a pause was never yielded for this call:
            # a bug in this file, and not one to run a call over.
            logger.error(
                "Paused call without an approval channel: %s", call.tool_name
            )
            return ToolResult(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                success=False,
                output="",
                error=(
                    "Internal error: this call was gated but never asked "
                    "about. It was not executed — nothing was approved."
                ),
            ), CallEffect.CONTINUE

        try:
            await pending.event.wait()
        finally:
            # Spent even when the generator is closed mid-wait (a
            # cancelled turn): a late or duplicate answer must land
            # nowhere instead of on the next pause.
            if self._pending is pending:
                self._pending = None

        chosen = pending.chosen_row
        granted_permission = (
            PermissionMode.AUTO
            if chosen is not None
            and chosen.level is ChoiceLevel.APPROVE_AUTO
            else None
        )
        return await self._tools.execute_gated(
            call,
            state=self._state,
            decision=decision,
            verdict=pending.meaning,
            answers=pending.answers,
            questions=pending.questions,
            declined=pending.declined,
            permission_mode=granted_permission,
        )

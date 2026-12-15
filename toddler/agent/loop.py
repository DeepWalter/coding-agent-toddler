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
from contextlib import aclosing, suppress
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
    ToolBackgrounded,
    ToolCallEnd,
    ToolCallStart,
)
from toddler.agent.handler import create_handler
from toddler.agent.state import AgentState
from toddler.agent.stop_conditions import StopConditionChecker
from toddler.config.models import TurnConfig
from toddler.llm import Message, MessageBlock, TokenUsage
from toddler.tools.base import AgentMode, ToolCall, ToolResult
from toddler.tools.builtin.todo import TodoItem
from toddler.tools.manager import (
    CallEffect,
    ImmediateCall,
    PausedCall,
    PreparedCall,
    ToolManager,
)
from toddler.tools.policy import PermissionMode
from toddler.tools.prompts import AnswerVerdict, PromptAnswer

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


#: The failed result every call skipped by a cancelled turn receives.
_SKIPPED_CANCELLED_ERROR = "Not executed: the user cancelled the turn."


def _result_block(call: ToolCall, result: ToolResult) -> MessageBlock:
    """Build the tool-result block fed back to the LLM for *call*."""
    output_text = (
        result.output
        if result.success
        else result.error or "Unknown error"
    )
    return MessageBlock.tool_result_block(
        call.tool_id,
        output_text,
        is_error=not result.success,
        metadata=result.metadata,
    )


def _skipped_result(call: ToolCall) -> ToolResult:
    """The result a call gets when the turn was cancelled before it ran."""
    return ToolResult(
        tool_id=call.tool_id,
        tool_name=call.tool_name,
        success=False,
        output="",
        error=_SKIPPED_CANCELLED_ERROR,
    )


# ---------------------------------------------------------------------------
# AgentLoop
# ---------------------------------------------------------------------------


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


@dataclass(eq=False)
class _RunningCall:
    """One call in flight: its execution task and its detach signal."""

    index: int
    call: ToolCall
    prepared: PreparedCall
    task: asyncio.Task[tuple[ToolResult, CallEffect]]
    detach: asyncio.Event
    backgroundable: bool
    backgrounded: bool = False


class AgentLoop:
    """Orchestrates the core tool-calling loop.

    Runs as an async generator yielding :class:`AgentEvent` objects.  The
    CLI layer (Phase 5) iterates over these to drive the display.

    The loop owns the turn and its event stream: the tool manager
    prepares each call, owns the pause channel, and produces the call's
    outcome; the loop yields :class:`AgentPaused` between the two phases
    so a front-end can answer the pause naturally — this gate is the
    only one a call passes.  The manager checkpoints what the decision
    says mutates.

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

    The loop starts in EXECUTE with gating at :attr:`PermissionMode.MANUAL`.
    A caller that wants another starting mode — a session seeding a
    switched conversation, an embedder — applies it through
    :meth:`set_permission_mode` (or :meth:`set_mode`) after construction.
    """

    def __init__(
        self,
        llm_provider: BaseLLMProvider,
        tool_manager: ToolManager,
        settings: Settings,
        *,
        context: ContextManager,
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
        self._state = AgentState()

        # Calls in the current assistant message that may still be moved
        # to the background, keyed by tool_id.  Filled while a batch
        # executes and cleared when the batch ends; background_tool_call
        # reads it from the front-end's control task.
        self._active_calls: dict[str, _RunningCall] = {}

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
        # A pause never survives a run: whatever one is left belongs to
        # a turn that ended without spending it.
        self._tools.clear_pause()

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
            # ``sr`` is None here: ``from_llm_stop_reason`` answers None
            # exactly for tool_use, and every other reason was a finish
            # returned above.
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

        The pause lives in the tool manager, which owns the validation;
        this method keeps the loop's public answering surface.
        """
        return self._tools.answer_call(tool_id, answers)

    def background_tool_call(self, tool_id: str) -> bool:
        """Move a running call to the background, freeing the loop.

        Returns ``True`` when *tool_id* names a call that is currently
        executing and may be detached: its tool is backgroundable, it is
        not already backgrounded or finished, and it is not waiting at an
        unsettled or declined pause.  ``False`` for a stale, unknown,
        paused, finished, or non-backgroundable call.  The call keeps
        running in its task; the loop proceeds to the next call in the
        same assistant message and still collects this result before the
        next LLM request.
        """
        handle = self._active_calls.get(tool_id)
        if handle is None:
            return False
        if (
            handle.backgrounded
            or handle.detach.is_set()
            or not handle.backgroundable
            or handle.task.done()
        ):
            return False
        if isinstance(handle.prepared, PausedCall):
            pending = handle.prepared.pause
            if (
                not pending.settled
                or pending.declined
                or pending.meaning is not AnswerVerdict.GRANTED
            ):
                return False
        handle.detach.set()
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
        approve/deny card or an ask-user prompt), :class:`ToolBackgrounded`
        when the user detaches a running call, :class:`ToolCallEnd` for
        each call, and a :class:`TodoUpdate` after any call whose
        execution changed the live todo list.  The manager prepares each
        call — availability, decision, prompt, and answer channel — and
        finishes it once the answer is in, producing the call's result
        and effect; a call refused or invalid at preparation never
        pauses.  Appends a :class:`MessageBlock` to *tool_result_blocks*
        for each completed call — the caller then feeds them back to the
        LLM — and records each call's effect on *batch* for the caller's
        stop decision.

        Every call cleared to execute runs in its own task.  Normally the
        loop waits for it; when the user requests backgrounding for it,
        the task keeps running in a pending set while the loop moves on to
        the next call in the same assistant message.  All results are
        joined before this method returns and stored in input-order slots,
        so the LLM history is byte-identical to a sequential run.

        Availability is evaluated per call against the loop's live
        state: an ``enter_plan_mode`` that succeeded earlier in this
        batch has already flipped the mode by the time the calls behind
        it are checked.

        A cancelled pause ends the run of calls: the remaining calls are
        not asked about or executed, but each still gets a
        :class:`ToolCallEnd` and a tool-result block, because the next
        request must answer every ``tool_call_id`` the assistant message
        carried.  Backgrounded calls still in flight are cancelled and
        answered the same way; completed ones keep their real results.
        """
        tool_result_blocks.clear()
        batch.effects.clear()

        slots: list[MessageBlock | None] = [None] * len(tool_calls)
        effects: list[CallEffect | None] = [None] * len(tool_calls)
        pending: set[_RunningCall] = set()
        unfinished: set[_RunningCall] = set()
        prepared_calls: list[PreparedCall] = []
        cancelled_tasks: list[asyncio.Task] = []
        active = self._active_calls
        active.clear()

        def emit_finished(
            handle: _RunningCall,
            result: ToolResult,
            effect: CallEffect | None,
        ) -> list[AgentEvent]:
            """Record *handle*'s result and return its completion events."""
            slots[handle.index] = _result_block(handle.call, result)
            if effect is not None:
                effects[handle.index] = effect
            unfinished.discard(handle)
            pending.discard(handle)
            if active.get(handle.call.tool_id) is handle:
                active.pop(handle.call.tool_id, None)
            events: list[AgentEvent] = [
                ToolCallEnd(
                    tool_id=handle.call.tool_id,
                    tool_name=handle.call.tool_name,
                    input=handle.call.parameters,
                    result=result,
                )
            ]
            todo_update = self._state.todos.take_update()
            if todo_update is not None:
                events.append(TodoUpdate(items=todo_update))
            return events

        def finish_skipped(
            index: int, call: ToolCall,
        ) -> list[AgentEvent]:
            """Answer a call that never started because the turn ended."""
            result = _skipped_result(call)
            slots[index] = _result_block(call, result)
            return [
                ToolCallEnd(
                    tool_id=call.tool_id,
                    tool_name=call.tool_name,
                    input=call.parameters,
                    result=result,
                )
            ]

        def cancel_remaining(
            current_index: int, current_call: ToolCall,
        ) -> list[AgentEvent]:
            """Handle a declined pause: cancel background work, skip the rest."""
            batch.cancelled = True
            batch.cancelled_tool_id = current_call.tool_id
            batch.cancelled_tool_name = current_call.tool_name
            events: list[AgentEvent] = []
            # Backgrounded calls from earlier in the message: keep real
            # results that already landed; cancel the rest and answer
            # them as skipped.
            for handle in sorted(pending, key=lambda h: h.index):
                if handle.task.done() and not handle.task.cancelled():
                    try:
                        result, effect = handle.task.result()
                    except Exception:
                        pass
                    else:
                        events.extend(
                            emit_finished(handle, result, effect)
                        )
                        continue
                if not handle.task.done():
                    handle.task.cancel()
                    cancelled_tasks.append(handle.task)
                events.extend(
                    emit_finished(handle, _skipped_result(handle.call), None)
                )
            # Calls after the declined one never started.
            for skipped_index in range(current_index + 1, len(tool_calls)):
                events.extend(
                    finish_skipped(
                        skipped_index, tool_calls[skipped_index],
                    )
                )
            return events

        try:
            for index, call in enumerate(tool_calls):
                tool = self._tools.get(call.tool_name)
                backgroundable = bool(
                    tool is not None and tool.backgroundable
                )
                yield ToolCallStart(
                    tool_id=call.tool_id,
                    tool_name=call.tool_name,
                    input=call.parameters,
                    backgroundable=backgroundable,
                )

                prepared = self._tools.prepare_call(call, self._state)
                prepared_calls.append(prepared)

                if isinstance(prepared, ImmediateCall):
                    slots[index] = _result_block(call, prepared.result)
                    effects[index] = prepared.effect
                    yield ToolCallEnd(
                        tool_id=call.tool_id,
                        tool_name=call.tool_name,
                        input=call.parameters,
                        result=prepared.result,
                    )
                    todo_update = self._state.todos.take_update()
                    if todo_update is not None:
                        yield TodoUpdate(items=todo_update)
                    continue

                if isinstance(prepared, PausedCall):
                    yield AgentPaused(
                        prompt=prepared.prompt,
                        tool_id=call.tool_id,
                    )

                task = asyncio.create_task(
                    self._tools.finish_call(prepared, state=self._state)
                )
                handle = _RunningCall(
                    index=index,
                    call=call,
                    prepared=prepared,
                    task=task,
                    detach=asyncio.Event(),
                    backgroundable=backgroundable,
                )
                active[call.tool_id] = handle
                unfinished.add(handle)

                detach_wait = asyncio.create_task(handle.detach.wait())
                try:
                    while True:
                        if task.done():
                            result, effect = task.result()
                            for event in emit_finished(
                                handle, result, effect,
                            ):
                                yield event
                            if effect is CallEffect.CANCELLED:
                                for event in cancel_remaining(index, call):
                                    yield event
                                return
                            break

                        waiters: set[asyncio.Task] = {
                            task, detach_wait,
                        }
                        waiters.update(p.task for p in pending)
                        done, _ = await asyncio.wait(
                            waiters, return_when=asyncio.FIRST_COMPLETED,
                        )

                        for finished in sorted(
                            [p for p in pending if p.task in done],
                            key=lambda h: h.index,
                        ):
                            p_result, p_effect = finished.task.result()
                            for event in emit_finished(
                                finished, p_result, p_effect,
                            ):
                                yield event

                        if task in done:
                            result, effect = task.result()
                            for event in emit_finished(
                                handle, result, effect,
                            ):
                                yield event
                            if effect is CallEffect.CANCELLED:
                                for event in cancel_remaining(index, call):
                                    yield event
                                return
                            break

                        if handle.detach.is_set():
                            handle.backgrounded = True
                            if active.get(call.tool_id) is handle:
                                active.pop(call.tool_id, None)
                            pending.add(handle)
                            yield ToolBackgrounded(
                                tool_id=call.tool_id,
                                tool_name=call.tool_name,
                            )
                            break
                finally:
                    detach_wait.cancel()
                    with suppress(asyncio.CancelledError):
                        await detach_wait

            # Join every backgrounded task; each one's real result still
            # lands before the next LLM request.
            while pending:
                done, _ = await asyncio.wait(
                    {p.task for p in pending},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for finished in sorted(
                    [p for p in pending if p.task in done],
                    key=lambda h: h.index,
                ):
                    result, effect = finished.task.result()
                    for event in emit_finished(finished, result, effect):
                        yield event
        finally:
            for handle in list(unfinished):
                if not handle.task.done():
                    handle.task.cancel()
                    cancelled_tasks.append(handle.task)
                elif not handle.task.cancelled():
                    try:
                        result, effect = handle.task.result()
                    except BaseException:
                        pass
                    else:
                        if slots[handle.index] is None:
                            slots[handle.index] = _result_block(
                                handle.call, result,
                            )
                            effects[handle.index] = effect
            unfinished.clear()
            pending.clear()
            for prepared in prepared_calls:
                self._tools.abandon_call(prepared)
            active.clear()
            if cancelled_tasks:
                await asyncio.gather(
                    *cancelled_tasks, return_exceptions=True,
                )

            tool_result_blocks.extend(
                block for block in slots if block is not None
            )
            batch.effects.extend(
                effect for effect in effects if effect is not None
            )

"""ToolManager and its availability policy — the tool boundary.

The manager composes the tool stack — the registry, the availability
policy, the permission policy, the executor, and the pause channel —
behind one entry point.  The loop asks for schemas and pumps events; the
manager prepares each call, owns the pause the user answers, and produces
the call's result and effect.  It never reaches into the pieces.  The
permission policy owns the session's file scope — each call's paths come
from the tool and are placed there — and is stateless about the mode: the
manager reads the live gating mode from the agent state and passes it in
on every decision.

Availability decides which tools a call may use in the current agent mode.
Every tool is registered in every mode: the registry is the same 15 tools,
in the same order, for the whole conversation, because adding or removing
a tool rewrites the serialized ``tools`` block the provider folds into the
leading prompt and invalidates its prefix cache.  Mode restrictions are
therefore enforced per call, here, instead of by arming and disarming
tools.

Two kinds of availability rule live here:

- **Static** — the tool's own ``available_modes`` declaration.
- **Dynamic** — ``enter_plan_mode`` additionally gets one entry per turn
  and is refused while the todo list has unfinished items.

The rules read the agent's live state, so an ``enter_plan_mode`` earlier
in the same assistant message is seen by the calls after it.  The loop
checks availability before the permission gate (so an unavailable
``propose_plan`` never opens an approval card), and
:meth:`ToolManager.execute` checks it again as defense in depth.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from toddler.tools.base import (
    AgentMode,
    BaseTool,
    CallAnalysis,
    ToolCall,
    ToolResult,
)
from toddler.tools.builtin import (
    ENTER_PLAN_MODE_NAME,
    PROPOSE_PLAN_NAME,
    TODO_TOOL_NAME,
)
from toddler.tools.executor import CheckpointCallback, ToolExecutor
from toddler.tools.locks import (
    LockRequest,
    PathLockTable,
    resolve_lock_request,
)
from toddler.tools.pause import PendingApproval
from toddler.tools.policy import (
    Decision,
    FileScopePolicy,
    Permission,
    PermissionManager,
    PermissionMode,
)
from toddler.tools.prompts import (
    AnswerVerdict,
    ChoiceLevel,
    PromptAnswer,
    Question,
    ToolCallPrompt,
)
from toddler.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from toddler.agent.state import AgentState

__all__ = [
    "MAX_PLAN_ENTRIES_PER_TURN",
    "CallEffect",
    "DirectCall",
    "ImmediateCall",
    "PausedCall",
    "PreparedCall",
    "ToolAvailabilityPolicy",
    "ToolDecision",
    "ToolManager",
]

logger = logging.getLogger(__name__)


class CallEffect(Enum):
    """What one call's outcome means for the rest of the turn.

    ``CONTINUE`` covers everything that does not end the turn — a call
    that ran, one refused by policy, one the model must fix, a feedback
    redirect, and answers to a question.  ``DENIED`` is the user saying
    no to this call at the gate; the turn continues unless every call in
    the message ends this way.  ``CANCELLED`` is the user pulling the
    pause itself, which ends the turn immediately.
    """

    CONTINUE = "continue"
    DENIED = "denied"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ToolDecision:
    """The gate's answer for one call: what it does, and what was decided.

    The preparation's :class:`CallAnalysis` rides with the decision: the
    inherent permission orders the checkpoint, the reach feeds the lock
    table and the refusal message, and the forbidden reason names a
    banned construct — one classification per call, and the pause and
    the execution cannot disagree about what was asked.  The permission
    is the tool's own answer, before the scope raised its risk: elevation
    changes what the gate does with the call, not whether it mutates.
    """

    permission: Permission | None   # None: the classification raised
    decision: Decision
    analysis: CallAnalysis | None = None

    @property
    def mutating(self) -> bool:
        """Whether the executor should checkpoint before running.

        A permission that could not be read counts as mutating: the call
        is about to run on an approval, and the safe direction is a
        checkpoint it may not have needed.
        """
        return self.permission is None or self.permission.is_mutating


# ---------------------------------------------------------------------------
# Prepared calls — one call, resolved to its next step
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedCall:
    """One call resolved to the next thing that must happen to it.

    :meth:`ToolManager.prepare_call` returns one of three shapes:
    :class:`ImmediateCall` already has its outcome, :class:`DirectCall`
    runs under its decision without asking, and :class:`PausedCall`
    waits on the user.  :meth:`ToolManager.finish_call` consumes it
    either way, so the loop never assembles a ``(result, effect)`` pair
    itself.
    """

    call: ToolCall


@dataclass(frozen=True)
class ImmediateCall(PreparedCall):
    """A call finished during preparation — refused or invalid."""

    result: ToolResult
    effect: CallEffect


@dataclass(frozen=True)
class DirectCall(PreparedCall):
    """A call that runs under *decision* without pausing."""

    decision: ToolDecision


@dataclass(frozen=True)
class PausedCall(PreparedCall):
    """A call waiting on the user's answer."""

    decision: ToolDecision
    prompt: ToolCallPrompt
    pause: PendingApproval


# ---------------------------------------------------------------------------
# Availability — which tools a call may use in the current mode
# ---------------------------------------------------------------------------

#: How many times one turn may enter plan mode.  A turn that starts in
#: PLAN has already spent its cycle.  The cap is a hard counter, so
#: clearing the todo list cannot buy another entry.
MAX_PLAN_ENTRIES_PER_TURN = 1


#: Refusals that name the corrective action, keyed by (tool, mode).
_MODE_REFUSALS: dict[tuple[str, AgentMode], str] = {
    (PROPOSE_PLAN_NAME, AgentMode.EXECUTE): (
        "propose_plan is not available in EXECUTE mode. It can only be "
        "called while researching in PLAN mode; continue the task or call "
        "enter_plan_mode first."
    ),
    (TODO_TOOL_NAME, AgentMode.PLAN): (
        "todo_write is not available in PLAN mode. Research with read/search "
        "tools and call propose_plan when ready; todo_write becomes "
        "available after the plan is approved."
    ),
    (ENTER_PLAN_MODE_NAME, AgentMode.PLAN): (
        "enter_plan_mode is not available in PLAN mode. The turn is already "
        "planning: research with read/search tools and call propose_plan "
        "when ready."
    ),
}

#: ``enter_plan_mode`` after this turn's cycle was spent.
_PLAN_CYCLE_SPENT = (
    "enter_plan_mode is not available: this turn has already used its plan "
    "cycle. Continue in EXECUTE mode."
)

#: ``enter_plan_mode`` while the todo list still has work in it.
_OPEN_TODOS = (
    "enter_plan_mode is not available while the todo list has unfinished "
    "items. Finish them, or clear the list with todo_write([]), before "
    "planning."
)


class ToolAvailabilityPolicy:
    """Answers whether a tool call may run in the agent's current state.

    Parameters
    ----------
    registry:
        The session's tool registry.  Availability is read from each
        tool's ``available_modes`` declaration.
    """

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def unavailable_reason(
        self, tool_name: str, state: AgentState,
    ) -> str | None:
        """Why *tool_name* may not be called in *state*, or ``None`` if it may.

        An unknown name answers ``None``: the executor owns the "Unknown
        tool" path, and reporting it twice would replace that error with
        an availability message.
        """
        tool = self._registry.get(tool_name)
        if tool is None:
            return None

        if state.mode not in tool.available_modes:
            return self._mode_refusal(tool, state.mode)

        if tool_name == ENTER_PLAN_MODE_NAME:
            # The counter is checked first: once the cycle is spent, the
            # model must not be told to clear todos it need not clear.
            if state.plan_entries >= MAX_PLAN_ENTRIES_PER_TURN:
                return _PLAN_CYCLE_SPENT
            if state.has_open_todos:
                return _OPEN_TODOS
        return None

    @staticmethod
    def _mode_refusal(tool: BaseTool, mode: AgentMode) -> str:
        """The refusal text for a tool called in a mode it does not allow."""
        specific = _MODE_REFUSALS.get((tool.name, mode))
        if specific is not None:
            return specific
        allowed = ", ".join(
            m.upper() for m in sorted(tool.available_modes)
        )
        return (
            f"{tool.name} is not available in {mode.upper()} mode "
            f"(available in {allowed})."
        )


class ToolManager:
    """The tool boundary one agent run talks to.

    Owns the registry, availability policy, permission policy, executor,
    live pause, and path-lock table.  The loop asks for schemas and pumps
    events; each call goes through :meth:`prepare_call` and
    :meth:`finish_call`, which together produce the call's result and
    effect.  The loop keeps the events — a pause can only be yielded by
    its generator — but never reaches into the pieces.

    Parameters
    ----------
    registry:
        The session's registry — the same object for the whole
        conversation, so the serialized tool list stays byte-stable.
    checkpoint_cb:
        Pre-execution hook for creating checkpoints before mutating
        tools.
    scope_policy:
        Where this session's workspace and restricted paths are.  Owned
        by the permission manager, which places the paths each tool
        reports; omitted, that manager falls back to the process working
        directory.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        checkpoint_cb: CheckpointCallback | None = None,
        scope_policy: FileScopePolicy | None = None,
    ) -> None:
        self._registry = registry
        self._availability = ToolAvailabilityPolicy(registry)
        self._permission_manager = PermissionManager(scope_policy)
        self._executor = ToolExecutor(
            registry, checkpoint_cb=checkpoint_cb,
        )
        # Serializes overlapping mutating executions.  Shared by every
        # concurrent call in a message and across turns of the session.
        self._path_locks = PathLockTable()
        # The live pause, if any.  One call at a time: the manager
        # prepares, answers, and finishes a call before the loop moves
        # to the next one.  See prepare_call / finish_call.
        self._pause: PendingApproval | None = None

    # ------------------------------------------------------------------
    # Registry
    # ------------------------------------------------------------------

    def to_api_schemas(self) -> list[dict]:
        """The serialized tool list for a request (byte-stable)."""
        return self._registry.to_api_schemas()

    def get(self, tool_name: str) -> BaseTool | None:
        """Resolve a tool, or ``None`` for an unknown name."""
        return self._registry.get(tool_name)

    def register(self, tool: BaseTool) -> None:
        """Register a tool (tests and plugins); reaches the next request."""
        self._registry.register(tool)

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------

    def unavailable_reason(
        self, tool_name: str, state: AgentState,
    ) -> str | None:
        """Why *tool_name* may not run in *state*, else ``None``."""
        return self._availability.unavailable_reason(tool_name, state)

    # ------------------------------------------------------------------
    # Permission
    # ------------------------------------------------------------------

    def decision_for(
        self, call: ToolCall, state: AgentState,
    ) -> ToolDecision:
        """Classify *call* and consult the gate with *state*'s mode.

        The tool answers for its own call once, through
        :meth:`~toddler.tools.base.BaseTool.analyze_call` — its inherent
        permission, its path reach, and any ban reason — and the
        permission manager places that reach against the session's
        workspace and restricted list, raises the risk to the floor the
        scope demands, and consults the mode.  Unknown tool ->
        ``Decision.ALLOW`` (the executor owns the "Unknown tool" path).
        A classification failure logs and asks; ``permission=None``
        makes it checkpoint as mutating.  The permission policy is
        stateless about the mode — the live mode rides in from the state
        on every decision.
        """
        tool = self._registry.get(call.tool_name)
        if tool is None:
            return ToolDecision(None, Decision.ALLOW)   # the executor errors
        try:
            analysis = tool.analyze_call(**call.parameters)
            scope = self._permission_manager.classify_reach(analysis.reach)
        except Exception:
            logger.exception(
                "Could not classify %s — asking", call.tool_name,
            )
            return ToolDecision(None, Decision.ASK)
        return ToolDecision(
            analysis.permission,
            self._permission_manager.decide(
                analysis.permission, scope, state.permission_mode,
            ),
            analysis=analysis,
        )

    # ------------------------------------------------------------------
    # Prompt
    # ------------------------------------------------------------------

    def build_call_prompt(self, call: ToolCall) -> ToolCallPrompt:
        """Build the approve/deny card for *call*.

        Raises for invalid arguments; the loop turns that into the
        correctable "Invalid <tool> call" result.  An unknown tool is
        unreachable here — it never reaches ``Decision.ASK``.
        """
        tool = self._registry.get(call.tool_name)
        if tool is None:
            raise LookupError(f"Unknown tool: '{call.tool_name}'")
        return tool.build_call_prompt(**call.parameters)

    # ------------------------------------------------------------------
    # Call lifecycle — prepare, answer, finish
    # ------------------------------------------------------------------

    def prepare_call(
        self, call: ToolCall, state: AgentState,
    ) -> PreparedCall:
        """Resolve *call* up to the point where it may need the user.

        Availability is checked first: an unavailable call is refused
        outright, so it can never grow an approval card the user would
        be asked to decide.  A call that needs no approval comes back as
        a :class:`DirectCall` for :meth:`finish_call` to execute; a call
        that does gets its prompt built and its pause channel opened
        here — the channel opens before the loop yields the pause, so an
        answer that arrives immediately has somewhere to land.
        Arguments the tool cannot present (an ``ask_user`` call with the
        wrong shape) never reach the user: the model gets a correctable
        error instead.

        The decision is reached once here and carried on the prepared
        call, so the pause and the execution can never disagree about
        what was asked — and the call's analysis rides with it, so the
        executor never classifies the call a second time.
        """
        reason = self.unavailable_reason(call.tool_name, state)
        if reason is not None:
            return ImmediateCall(
                call=call,
                result=ToolResult(
                    tool_id=call.tool_id,
                    tool_name=call.tool_name,
                    success=False,
                    output="",
                    error=reason,
                ),
                effect=CallEffect.CONTINUE,
            )

        decision = self.decision_for(call, state)
        if decision.decision is not Decision.ASK:
            return DirectCall(call=call, decision=decision)

        try:
            prompt = self.build_call_prompt(call)
        except Exception as exc:
            return ImmediateCall(
                call=call,
                result=ToolResult(
                    tool_id=call.tool_id,
                    tool_name=call.tool_name,
                    success=False,
                    output="",
                    error=(
                        f"Invalid {call.tool_name} call: {exc} "
                        "Fix the arguments and call it again."
                    ),
                ),
                effect=CallEffect.CONTINUE,
            )

        if self._pause is not None:
            logger.warning(
                "Opening a pause while one is open: %s",
                self._pause.tool_id,
            )
        pending = PendingApproval(call.tool_id, prompt.choices)
        self._pause = pending
        return PausedCall(
            call=call,
            decision=decision,
            prompt=prompt,
            pause=pending,
        )

    def answer_call(
        self,
        tool_id: str,
        answers: list[PromptAnswer] | None,
    ) -> bool:
        """Answer the pending pause and unblock the waiting call.

        *answers* is one :class:`PromptAnswer` per choice the pause asks
        about — exactly one for a single gate, one per question for an
        ask-user pause.  ``None`` cancels the pause: nothing it held
        runs, the run of calls ends, and the turn is cancelled.  A
        cancelled ask-user pause still answers with its parsed questions
        in a failed result, though the tool itself does not run.

        Returns ``False`` when nothing is waiting, when *tool_id* names
        a different call (a stale or multi-tab answer), when the call
        has already been settled, or when *answers* is not a valid
        answer to this pause — in which case the pause stays open and
        the caller may retry with a corrected payload.  The verdict that
        accepted the answers is recorded with them, so the paused call
        acts on it without classifying them a second time.
        """
        pending = self._pause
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

    async def finish_call(
        self, prepared: PreparedCall, *, state: AgentState,
    ) -> tuple[ToolResult, CallEffect]:
        """Produce *prepared*'s result and what it means for the turn.

        An :class:`ImmediateCall` returns the outcome it already has.  A
        :class:`DirectCall` runs under its recorded decision.  A
        :class:`PausedCall` waits here until the front-end answers or
        declines, then executes under the recorded decision.

        "Approve and run automatic" is resolved here — the manager is
        the only layer holding the answer — and injected into the
        granted call as its private ``permission_mode`` argument.  The
        tool applies the switch inside ``execute``, together with its
        own state effects, so one logical change produces one
        notification.  Whether it applies before or after its work is
        the tool's call: ``propose_plan`` validates first and applies on
        success.
        """
        if isinstance(prepared, ImmediateCall):
            return prepared.result, prepared.effect

        if isinstance(prepared, PausedCall):
            pending = prepared.pause
            try:
                await pending.event.wait()
            finally:
                # Spent even when a cancelled turn closes the loop
                # mid-wait: a late or duplicate answer must land nowhere
                # instead of on the next pause.
                self._release(pending)

            permission_mode = (
                PermissionMode.AUTO
                if pending.chosen_row is not None
                and pending.chosen_row.level is ChoiceLevel.APPROVE_AUTO
                else None
            )
            return await self.execute_gated(
                prepared.call,
                state=state,
                decision=prepared.decision,
                verdict=pending.meaning,
                answers=pending.answers,
                questions=pending.questions,
                declined=pending.declined,
                permission_mode=permission_mode,
            )

        return await self.execute_gated(
            prepared.call,
            state=state,
            decision=prepared.decision,
        )

    def abandon_call(self, prepared: PreparedCall) -> None:
        """Release *prepared*'s pause if it is still the open one.

        The loop calls this when a turn is cancelled at the pause: the
        generator is closed before :meth:`finish_call` is reached, so
        the channel it opened must be retired here.  The identity check
        keeps a late close from dropping a newer call's pause.
        """
        if isinstance(prepared, PausedCall):
            self._release(prepared.pause)

    def clear_pause(self) -> None:
        """Drop an unspent pause left over from an earlier run.

        A pause never survives a run: a new run starts with no call
        waiting, so whatever is left belongs to a turn that ended —
        cancelled or otherwise — without spending it.  The manager
        outlives the loop it serves (a conversation switch builds a new
        loop over the same manager), so the loop must say so.
        """
        self._pause = None

    def _release(self, pending: PendingApproval) -> None:
        """Retire *pending* if it is still the manager's open pause."""
        if self._pause is pending:
            self._pause = None

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _lock_request_for(
        self, call: ToolCall, decision: ToolDecision,
    ) -> LockRequest:
        """The lock request for *call*, from its prepared analysis.

        Falls back to analyzing a call whose decision was built by hand
        without one.  An unknown tool or an empty reach reserves
        nothing; a failure to place the reach serializes exclusively.
        """
        tool = self._registry.get(call.tool_name)
        if tool is None:
            return LockRequest()
        analysis = decision.analysis
        if analysis is None:
            try:
                analysis = tool.analyze_call(**call.parameters)
            except Exception:
                logger.exception(
                    "Could not resolve lock reach for %s — serializing",
                    call.tool_name,
                )
                return LockRequest(exclusive=True)
        try:
            return resolve_lock_request(
                analysis.permission, analysis.reach,
            )
        except Exception:
            logger.exception(
                "Could not resolve lock reach for %s — serializing",
                call.tool_name,
            )
            return LockRequest(exclusive=True)

    async def execute(
        self,
        call: ToolCall,
        *,
        state: AgentState,
        decision: ToolDecision,
        extra_params: dict[str, Any] | None = None,
    ) -> ToolResult:
        """Enforce availability, then run *call* under *decision*.

        An unavailable call returns the policy's failed result without a
        checkpoint or a run.  Otherwise the executor takes the checkpoint
        ordered by ``decision.mutating`` and runs the tool, injecting
        *extra_params* for a paused ask-user call.  An unknown tool is
        answered by the executor's "Unknown tool" result.

        A call holds path reservations across the checkpoint and the tool
        body, built from the preparation's analysis: read reservations
        share with reads and exclude writers, write reservations exclude
        both.  Overlapping calls wait for the earlier one to finish; an
        unresolved read takes a global read barrier and an unresolved or
        unplaceable write serializes exclusively.

        Every call also receives ``agent_state=state`` — the same
        mutable object the loop holds, so a mode or todo change is
        visible to the next call.  Tools that do not act on the agent
        state ignore the keyword.  A tool that opts in
        (:attr:`~toddler.tools.base.BaseTool.accepts_call_analysis`)
        also receives the prepared ``call_analysis``.
        """
        reason = self.unavailable_reason(call.tool_name, state)
        if reason is not None:
            return ToolResult(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                success=False,
                output="",
                error=reason,
            )
        injected = dict(extra_params or {})
        injected["agent_state"] = state
        tool = self._registry.get(call.tool_name)
        if (
            tool is not None
            and tool.accepts_call_analysis
            and decision.analysis is not None
        ):
            injected["call_analysis"] = decision.analysis
        request = self._lock_request_for(call, decision)
        async with self._path_locks.acquire(request):
            return await self._executor.execute(
                call,
                mutating=decision.mutating,
                extra_params=injected,
            )

    async def execute_gated(
        self,
        call: ToolCall,
        *,
        state: AgentState,
        decision: ToolDecision,
        verdict: AnswerVerdict | None = None,
        answers: list[PromptAnswer] | None = None,
        questions: tuple[Question, ...] | None = None,
        declined: bool = False,
        permission_mode: PermissionMode | None = None,
    ) -> tuple[ToolResult, CallEffect]:
        """Produce *call*'s result and what it means for the turn.

        This is the whole per-call outcome under *decision*:

        - an unknown tool answers with the executor's "Unknown tool";
        - ``DENY`` answers with the blocked-policy message — the call
          never runs;
        - ``ALLOW`` runs it;
        - ``ASK`` expects the caller to have paused and settled the
          answer, and passes the recorded *verdict* with the pause's
          *answers* and *questions*.  ``GRANTED`` runs the call
          (injecting the ask-user payload), ``FEEDBACK`` refuses it with
          the user's words, ``DENIED`` refuses it, and *declined* — a
          cancelled pause — ends the turn.

        *permission_mode* is the manager's resolution of an
        ``APPROVE_AUTO`` row: for a granted single gate it joins the
        private injected arguments, and the tool applies it inside
        ``execute``.  ``None`` means the gate did not change gating; the
        keyword is then never injected.

        The events stay with the loop; this method only reads the answer
        that settled the pause.
        """
        tool = self._registry.get(call.tool_name)
        if tool is None:
            return ToolResult(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                success=False,
                output="",
                error=f"Unknown tool: '{call.tool_name}'",
            ), CallEffect.CONTINUE

        if decision.decision is Decision.DENY:
            logger.warning("Blocked call: %s", call.tool_name)
            return ToolResult(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                success=False,
                output="",
                error=self._permission_manager.blocked_message(
                    tool,
                    call.parameters,
                    permission=decision.permission,
                    analysis=decision.analysis,
                ),
            ), CallEffect.CONTINUE

        # Nothing to ask — go straight to execution.
        if decision.decision is Decision.ALLOW:
            return await self.execute(
                call, state=state, decision=decision,
            ), CallEffect.CONTINUE

        # ASK — the pause has settled.  A declined pause is not a
        # denial: the user withdrew the question itself, so the turn
        # ends.  A granted question pause runs with the questions the
        # gate parsed and the answers injected, so the tool formats the
        # result.
        if declined:
            return _declined_result(call, questions), CallEffect.CANCELLED

        if verdict is AnswerVerdict.GRANTED:
            extra_params: dict[str, Any] = {}
            if questions is not None:
                extra_params["answers"] = answers
                extra_params["parsed_questions"] = questions
            if permission_mode is not None:
                extra_params["permission_mode"] = permission_mode
            return await self.execute(
                call,
                state=state,
                decision=decision,
                extra_params=extra_params or None,
            ), CallEffect.CONTINUE

        # A granted answer ran above and an invalid one never settles,
        # so the recorded verdict here is FEEDBACK or DENIED.
        if verdict is AnswerVerdict.FEEDBACK:
            return _feedback_result(call, answers), CallEffect.CONTINUE

        return _denied_result(call), CallEffect.DENIED


def _declined_result(
    call: ToolCall, questions: tuple[Question, ...] | None,
) -> ToolResult:
    """The outcome of a pause the user cancelled.

    A cancelled question pause still answers with the questions it
    asked — the durable Q&A record — even though the tool never ran.
    """
    if questions is not None:
        return ToolResult(
            tool_id=call.tool_id,
            tool_name=call.tool_name,
            success=False,
            output="",
            error=(
                "The user cancelled these questions. No answers "
                "were given; they will decide what to do next."
            ),
            metadata={
                "questions": [q.to_dict() for q in questions],
                "declined": True,
            },
        )
    return ToolResult(
        tool_id=call.tool_id,
        tool_name=call.tool_name,
        success=False,
        output="",
        error=(
            "The user cancelled this tool call. It was not executed."
        ),
    )


def _feedback_result(
    call: ToolCall, answers: list[PromptAnswer] | None,
) -> ToolResult:
    """A feedback row refuses the call but keeps the turn going — the
    user's words are the correction the model should act on."""
    error = "The user did not approve this call; it was not executed."
    content = (
        answers[0].content
        if answers and answers[0].content
        else None
    )
    if content:
        error += f" They asked you to change it: {content}"
    return ToolResult(
        tool_id=call.tool_id,
        tool_name=call.tool_name,
        success=False,
        output="",
        error=error,
    )


def _denied_result(call: ToolCall) -> ToolResult:
    """A denial refuses the call; the caller decides from the batch
    whether the turn survives."""
    return ToolResult(
        tool_id=call.tool_id,
        tool_name=call.tool_name,
        success=False,
        output="",
        error="User denied permission to execute this tool.",
    )

"""ToolManager — the tool boundary one agent run talks to.

The manager composes the session's tool stack — the registry, the
availability policy, the permission policy, and the executor — behind one
entry point.  The loop asks for schemas, a decision, a prompt, and the
result; it never reaches into the pieces.  The permission policy is
stateless about the mode: the manager reads the live gating mode from the
agent state and passes it in on every decision.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any

from toddler.agent.state import AgentState
from toddler.agent.tool_availability import ToolAvailabilityPolicy
from toddler.tools.base import BaseTool, ToolCall, ToolResult
from toddler.tools.executor import CheckpointCallback, ToolExecutor
from toddler.tools.policy import (
    Decision,
    Permission,
    PermissionManager,
    PermissionMode,
    blocked_message,
)
from toddler.tools.prompts import (
    AnswerVerdict,
    PromptAnswer,
    Question,
    ToolCallPrompt,
)
from toddler.tools.registry import ToolRegistry

__all__ = [
    "CallEffect",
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

    The tier rides with the decision because the executor orders its
    checkpoint by it — one classification per call, and the pause and the
    execution cannot disagree about what was asked.
    """

    permission: Permission | None   # None: the classification raised
    decision: Decision

    @property
    def mutating(self) -> bool:
        """Whether the executor should checkpoint before running.

        A tier that could not be read counts as mutating: the call is
        about to run on an approval, and the safe direction is a
        checkpoint it may not have needed.
        """
        return self.permission is None or self.permission.is_mutating


class ToolManager:
    """The tool boundary one agent run talks to.

    Owns the registry, availability policy, and executor.  The loop asks
    for schemas, a decision, a prompt, and the result; it never reaches
    into the pieces.

    Parameters
    ----------
    registry:
        The session's registry — the same object for the whole
        conversation, so the serialized tool list stays byte-stable.
    checkpoint_cb:
        Pre-execution hook for creating checkpoints before mutating
        tools.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        checkpoint_cb: CheckpointCallback | None = None,
    ) -> None:
        self._registry = registry
        self._availability = ToolAvailabilityPolicy(registry)
        self._permission_manager = PermissionManager()
        self._executor = ToolExecutor(
            registry, checkpoint_cb=checkpoint_cb,
        )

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

        Unknown tool -> ``Decision.ALLOW`` (the executor owns the
        "Unknown tool" path).  A classification failure logs and asks;
        ``permission=None`` makes it checkpoint as mutating.  The
        permission policy is stateless — the live mode rides in from the
        state on every decision.
        """
        tool = self._registry.get(call.tool_name)
        if tool is None:
            return ToolDecision(None, Decision.ALLOW)   # the executor errors
        try:
            perm = tool.get_permission(**call.parameters)
            scope = tool.get_file_scope(**call.parameters)
        except Exception:
            logger.exception(
                "Could not classify %s — asking", call.tool_name,
            )
            return ToolDecision(None, Decision.ASK)
        return ToolDecision(
            perm,
            self._permission_manager.decide(
                perm, scope, state.permission_mode,
            ),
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
    # Execution
    # ------------------------------------------------------------------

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

        Every call also receives ``agent_state=state`` — the same
        mutable object the loop holds, so a mode or todo change is
        visible to the next call.  Tools that do not act on the agent
        state ignore the keyword.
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

        *permission_mode* is the loop's resolution of an ``APPROVE_AUTO``
        row: for a granted single gate it joins the private injected
        arguments, and the tool applies it inside ``execute``.  ``None``
        means the gate did not change gating; the keyword is then never
        injected.

        The caller keeps the pause channel and the events; this method
        only reads the answer that settled them.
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
            logger.warning("Blocked restricted call: %s", call.tool_name)
            return ToolResult(
                tool_id=call.tool_id,
                tool_name=call.tool_name,
                success=False,
                output="",
                error=blocked_message(tool, call.parameters),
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

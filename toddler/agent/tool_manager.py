"""ToolManager — the tool boundary one agent run talks to.

The manager composes the session's tool stack — the registry, the
availability policy, and the executor — behind one entry point.  The
loop asks for schemas, a decision, a prompt, and the result; it never
reaches into the pieces.  The permission manager travels in the turn
state, so the live gating mode is the session's own object.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from toddler.agent.loop_state import AgentLoopState
from toddler.agent.tool_availability import ToolAvailabilityPolicy
from toddler.tools.base import BaseTool, ToolCall, ToolResult
from toddler.tools.executor import CheckpointCallback, ToolExecutor
from toddler.tools.policy import Decision, Permission
from toddler.tools.prompts import ToolCallPrompt
from toddler.tools.registry import ToolRegistry

__all__ = [
    "ToolDecision",
    "ToolManager",
]

logger = logging.getLogger(__name__)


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
        self, tool_name: str, state: AgentLoopState,
    ) -> str | None:
        """Why *tool_name* may not run in *state*, else ``None``."""
        return self._availability.unavailable_reason(tool_name, state)

    # ------------------------------------------------------------------
    # Permission
    # ------------------------------------------------------------------

    def decision_for(
        self, call: ToolCall, state: AgentLoopState,
    ) -> ToolDecision:
        """Classify *call* and consult the gate's mode from *state*.

        Unknown tool -> ``Decision.ALLOW`` (the executor owns the
        "Unknown tool" path).  A classification failure logs and asks;
        ``permission=None`` makes it checkpoint as mutating.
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
            perm, state.permission_manager.decide(perm, scope),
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
        state: AgentLoopState,
        decision: ToolDecision,
        extra_params: dict[str, Any] | None = None,
    ) -> ToolResult:
        """Enforce availability, then run *call* under *decision*.

        An unavailable call returns the policy's failed result without a
        checkpoint or a run.  Otherwise the executor takes the checkpoint
        ordered by ``decision.mutating`` and runs the tool, injecting
        *extra_params* for a paused ask-user call.  An unknown tool is
        answered by the executor's "Unknown tool" result.

        Every call also receives ``loop_state=state`` — the same mutable
        object the loop holds, so a mode or todo change is visible to
        the next call.  Tools that do not act on the turn ignore the
        keyword.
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
        injected["loop_state"] = state
        return await self._executor.execute(
            call,
            mutating=decision.mutating,
            extra_params=injected,
        )

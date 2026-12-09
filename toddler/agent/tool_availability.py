"""Tool availability — which tools a call may use in the current mode.

Every tool is registered in every mode.  The registry is the same 15
tools, in the same order, for the whole conversation: adding or removing a
tool rewrites the serialized ``tools`` block the provider folds into the
leading prompt, which invalidates its prefix cache for every message
behind it.  Mode restrictions are therefore enforced per call, here,
instead of by arming and disarming tools.

Two kinds of rule live in this module:

- **Static** — the tool's own ``available_modes`` declaration.
- **Dynamic** — ``enter_plan_mode`` additionally gets one entry per turn
  and is refused while the todo list has unfinished items.

The rules read the turn's live :class:`~toddler.agent.loop_state.
AgentLoopState`, so a ``enter_plan_mode`` earlier in the same assistant
message is seen by the calls after it.

The loop checks availability before the permission gate (so an
unavailable ``propose_plan`` never opens an approval card), and
:meth:`~toddler.agent.tool_manager.ToolManager.execute` checks it again
as defense in depth.
"""

from __future__ import annotations

from toddler.agent.loop_state import AgentLoopState
from toddler.tools.base import AgentMode, BaseTool
from toddler.tools.plan import ENTER_PLAN_MODE_NAME, PROPOSE_PLAN_NAME
from toddler.tools.registry import ToolRegistry
from toddler.tools.todo import TODO_TOOL_NAME

__all__ = [
    "MAX_PLAN_ENTRIES_PER_TURN",
    "ToolAvailabilityPolicy",
]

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
        self, tool_name: str, state: AgentLoopState,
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

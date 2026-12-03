"""Agent state machine — mode management across turns.

Covers all operational states and valid transitions.  Provides the
plan-mode workflow (explore → propose → approve → execute): the user asks
for it (``/plan`` or ``--plan``), or the model enters it mid-turn with
``enter_plan_mode``.

The plan data model and the proposal/approval workflow live with their
tools; the state machine only tracks the current operational mode and
validates transitions.

Plan mode is *sticky across turns*: a plan turn that ends without an
approval — the user denied the proposal, cancelled the pause, or the
model simply ended the turn — leaves the machine in ``PLAN``, and the
next user message continues planning.  Only an approved plan (which
moves the turn to ``EXECUTING``) or an explicit ``/mode manual|auto``
(see :meth:`AgentStateMachine.leave_plan`) ends it.  A turn that ends
normally outside ``PLAN`` settles in ``FINISHED``; an interrupted turn
keeps its mode too.

State diagram (see ``docs/plans/plan.md``):

```
    IDLE ──► begin_turn ──► EXECUTING ──► FINISHED
               │                  │
               └──► PLAN ◄────────┘   (enter_plan_mode, mid-turn)
                      │
                      ├──► EXECUTING   (approved)
                      ├──► PLAN        (next turn after reject/cancel)
                      └──► FINISHED    (left via /mode manual|auto)
```
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from enum import Enum

__all__ = [
    "AgentMode",
    "AgentStateMachine",
]

logger = logging.getLogger(__name__)


# ============================================================================
# AgentMode — operational modes
# ============================================================================


class AgentMode(Enum):
    """Operating modes for the agent loop.

    There are two active operational states (plus IDLE / FINISHED
    bookends):

    * **EXECUTING** — normal tool-calling loop; make changes to accomplish
      the user's request.  An approved plan runs here too.  The model may
      enter PLAN mid-turn with ``enter_plan_mode`` before making changes.
    * **PLAN** — research-only planning; the model explores, calls
      ``propose_plan``, and waits for the user's decision inside the loop.
    """

    IDLE = "idle"
    EXECUTING = "executing"
    PLAN = "plan"
    FINISHED = "finished"

    # ------------------------------------------------------------------
    # Convenience checks
    # ------------------------------------------------------------------

    @property
    def is_plan_related(self) -> bool:
        """Return ``True`` when the mode is the plan phase."""
        return self is AgentMode.PLAN

    @property
    def is_terminal(self) -> bool:
        """Return ``True`` when the agent has stopped (IDLE or FINISHED)."""
        return self in (AgentMode.IDLE, AgentMode.FINISHED)

    @property
    def is_active(self) -> bool:
        """Return ``True`` when the agent is actively processing."""
        return not self.is_terminal

    @property
    def display_label(self) -> str:
        """Short user-facing mode label for the REPL header."""
        return "PLAN" if self.is_plan_related else "EXECUTE"


# ============================================================================
# AgentStateMachine
# ============================================================================


class AgentStateMachine:
    """Manages the agent's operational mode and validates state transitions.

    The state machine drives the plan-mode workflow and provides helpers for
    mode-specific behaviour (system prompt selection, tool auto-approval).

    Parameters
    ----------
    initial_mode:
        The starting mode.  Defaults to :attr:`AgentMode.IDLE`.

    Usage
    -----

    .. code-block:: python

        sm = AgentStateMachine()

        # Choose the turn's starting mode:
        mode = sm.begin_turn(force_plan=False)  # EXECUTING or PLAN

        # After the user approves the proposed plan:
        sm.transition(AgentMode.EXECUTING)
    """

    # ------------------------------------------------------------------
    # Valid transitions (source → set of valid destinations)
    # ------------------------------------------------------------------

    _VALID_TRANSITIONS: dict[AgentMode, set[AgentMode]] = {
        AgentMode.IDLE: {
            AgentMode.EXECUTING,
            AgentMode.PLAN,
        },
        AgentMode.EXECUTING: {
            AgentMode.PLAN,       # enter_plan_mode — the model asked to plan
            AgentMode.FINISHED,
        },
        AgentMode.PLAN: {
            AgentMode.EXECUTING,  # plan approved — execution is ordinary
            AgentMode.FINISHED,   # rejected / ended without a plan
        },
        AgentMode.FINISHED: {
            AgentMode.IDLE,  # reset for next turn
        },
    }

    # ------------------------------------------------------------------
    # Constructor
    # ------------------------------------------------------------------

    def __init__(
        self,
        initial_mode: AgentMode = AgentMode.IDLE,
    ) -> None:
        self._mode = initial_mode
        self._previous_mode: AgentMode | None = None
        self._plan_pending: bool = False
        """When ``True``, the next user message should trigger plan mode.

        Set by the ``/plan`` slash command and consumed by
        :meth:`begin_turn`.
        """
        # Observers notified after every successful transition.  The web
        # server subscribes to push ``mode_label`` / ``permission_mode`` /
        # ``gating_editable`` to the frontend whenever the machine moves —
        # e.g. ``enter_plan_mode`` switching the turn mid-run.
        self._observers: list[Callable[[AgentStateMachine], None]] = []

    # ------------------------------------------------------------------
    # Observers
    # ------------------------------------------------------------------

    def add_observer(
        self, observer: Callable[[AgentStateMachine], None],
    ) -> None:
        """Register *observer* to be called after every successful
        transition.

        The observer receives the state machine itself (so it can read
        :attr:`current_mode`); it is called synchronously, so it must not
        block.  No-op for the CLI — only subscribers (the web runner)
        pay for this.
        """
        self._observers.append(observer)

    def notify_observers(self) -> None:
        """Call all registered observers.

        Also invoked by callers (e.g. :class:`SessionManager` after a
        permission-gating change) when machine-adjacent state that feeds
        the UI payload changes without a transition.
        """
        for observer in self._observers:
            observer(self)

    # ------------------------------------------------------------------
    # Mode accessors
    # ------------------------------------------------------------------

    @property
    def current_mode(self) -> AgentMode:
        """The current operational mode."""
        return self._mode

    @property
    def previous_mode(self) -> AgentMode | None:
        """The mode before the most recent transition."""
        return self._previous_mode

    @property
    def plan_pending(self) -> bool:
        """Whether ``/plan`` was used and the next message should trigger."""
        return self._plan_pending

    @property
    def is_plan(self) -> bool:
        """Whether the machine is in the plan phase."""
        return self._mode is AgentMode.PLAN

    @property
    def is_executing(self) -> bool:
        """Whether the machine is in the ordinary execution loop."""
        return self._mode is AgentMode.EXECUTING

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------

    def transition(self, target: AgentMode) -> bool:
        """Attempt to transition to *target*.

        Returns ``True`` on success, ``False`` if the transition is invalid.
        A warning is logged on invalid transitions.
        """
        valid = self._VALID_TRANSITIONS.get(self._mode, set())
        if target not in valid:
            logger.warning(
                f"Invalid state transition: {self._mode.value} → "
                f"{target.value}.  Valid targets: "
                f"{[t.value for t in valid]}."
            )
            return False

        logger.debug(
            f"State transition: {self._mode.value} → {target.value}"
        )
        self._previous_mode = self._mode
        self._mode = target
        self.notify_observers()
        return True

    def begin_turn(self, *, force_plan: bool = False) -> AgentMode:
        """Pick the mode a new turn starts in and transition to it.

        This is the main entry point for the CLI layer.  An open plan
        survives from the previous turn — a plan turn that ended without
        an approval leaves the machine in PLAN and the next message
        continues it, no flag required.  Otherwise plan mode is entered
        only when the user asked for it: *force_plan* (``--plan``) or the
        pending ``/plan`` flag.  Otherwise the turn starts in EXECUTING,
        where the model may still enter plan mode mid-turn with
        ``enter_plan_mode``.

        Parameters
        ----------
        force_plan:
            When ``True`` (e.g. the ``--plan`` CLI flag), plan mode is
            forced.

        Returns
        -------
        AgentMode
            The new current mode (``EXECUTING`` or ``PLAN``).
        """
        should_plan = force_plan or self._plan_pending
        self._plan_pending = False  # consume the flag

        # The sticky-plan rule: an open plan resumes as-is.  An explicit
        # flag only matters when no plan is already open.
        if self._mode is AgentMode.PLAN:
            return self._mode

        # FINISHED (a normal end) and EXECUTING (an interrupted end)
        # leftovers normalize through IDLE before the new mode is chosen.
        if self._mode is not AgentMode.IDLE:
            self.reset()

        target = AgentMode.PLAN if should_plan else AgentMode.EXECUTING
        self.transition(target)
        return self._mode

    def reset(self) -> None:
        """Reset to IDLE, discarding the leftover mode (an open plan included).

        :meth:`begin_turn` calls this to normalize a FINISHED (or
        interrupted EXECUTING) leftover before choosing the new turn's
        mode.  An open PLAN is returned by ``begin_turn`` as-is instead,
        so a plan survives across messages until it is approved or
        :meth:`leave_plan` is called.

        Observers are *not* notified — unlike :meth:`transition`.  This
        runs between turns, where the mode is not live.
        """
        self._mode = AgentMode.IDLE
        self._previous_mode = None

    def mark_finished(self) -> None:
        """Transition to FINISHED from any active mode."""
        if self._mode in (AgentMode.IDLE, AgentMode.FINISHED):
            return
        self.transition(AgentMode.FINISHED)

    # ------------------------------------------------------------------
    # Plan mode flags
    # ------------------------------------------------------------------

    def flag_plan_pending(self) -> None:
        """Mark that the next user message should trigger plan mode.

        Called by the ``/plan`` slash command.
        """
        self._plan_pending = True

    def clear_plan_pending(self) -> None:
        """Cancel a pending plan flag set by ``/plan``.

        Called by ``/mode manual`` and ``/mode auto`` so the next turn
        starts in execute mode rather than plan mode.
        """
        self._plan_pending = False

    def leave_plan(self) -> bool:
        """End an open plan without a decision — the user left plan mode.

        A plan turn that ends without an approval (rejected, cancelled,
        or ended normally) keeps the machine in PLAN so the next message
        continues planning.  ``/mode manual|auto`` — and the web mode
        picker's equivalent — call this to drop it.  Returns ``True``
        when a plan was open.
        """
        if self._mode is not AgentMode.PLAN:
            return False
        self.transition(AgentMode.FINISHED)
        return True

    # ------------------------------------------------------------------
    # Mode → system prompt mapping
    # ------------------------------------------------------------------

    def get_mode_hint(self) -> str:
        """Return the mode string expected by
        :class:`~toddler.context.builder.SystemPromptBuilder`.

        Maps internal :class:`AgentMode` values to the strings that
        :meth:`SystemPromptBuilder.build` understands: ``"execute"`` or
        ``"plan"``.
        """
        _map: dict[AgentMode, str] = {
            AgentMode.EXECUTING: "execute",
            AgentMode.PLAN: "plan",
        }
        return _map.get(self._mode, "execute")

    def get_system_prompt_extension(self) -> str:
        """Return mode-specific instructions for the current mode.

        These are appended to the system prompt.  For convenience, this
        delegates to :class:`SystemPromptBuilder` via :meth:`get_mode_hint`
        so callers don't need both objects.
        """
        from toddler.context.builder import SystemPromptBuilder

        hint = self.get_mode_hint()
        return SystemPromptBuilder.mode_instructions(hint)

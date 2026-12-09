"""Session state machine — the lifecycle of a session's turns.

The machine tracks only whether a session is idle, running a turn, or
has finished its last turn.  It knows nothing about PLAN/EXECUTE: that
is the turn's own mode (``AgentLoopState.mode``), seeded at turn start
and written by the control tools during the turn.

:attr:`SessionStateMachine.next_pending_mode` is the cross-turn
plan/execute intent.  A user command (``/plan``, ``/mode plan|manual|
auto``) sets it while the session is idle; the session writes the
finished turn's mode back at turn end, which is what makes an
unapproved plan sticky across messages.  The loop itself never sees the
machine — it reads the turn's own state.

State diagram::

    IDLE ──► begin_turn ──► RUNNING ──► mark_finished ──► FINISHED
      ▲                                                   │
      └────────────────── reset() ◄───────────────────────┘
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from enum import Enum

from toddler.tools.base import AgentMode

__all__ = [
    "SessionMode",
    "SessionStateMachine",
]

logger = logging.getLogger(__name__)


# ============================================================================
# SessionMode — lifecycle states
# ============================================================================


class SessionMode(Enum):
    """The lifecycle state of a session.

    * **IDLE** — no turn has run since the machine was reset.
    * **RUNNING** — a turn is in progress.
    * **FINISHED** — the last turn ended (normally, stopped, or
      cancelled).  ``begin_turn`` normalizes it before the next turn.
    """

    IDLE = "idle"
    RUNNING = "running"
    FINISHED = "finished"


# ============================================================================
# SessionStateMachine
# ============================================================================


class SessionStateMachine:
    """Manages the session's lifecycle and the next turn's mode intent.

    Parameters
    ----------
    initial_mode:
        The starting lifecycle state.  Defaults to
        :attr:`SessionMode.IDLE`.

    Usage
    -----

    .. code-block:: python

        sm = SessionStateMachine()

        sm.next_pending_mode = AgentMode.PLAN   # /plan, before the turn
        sm.begin_turn()                    # IDLE -> RUNNING
        ...
        sm.mark_finished()                 # RUNNING -> FINISHED
    """

    # ------------------------------------------------------------------
    # Valid transitions (source → set of valid destinations)
    # ------------------------------------------------------------------

    _VALID_TRANSITIONS: dict[SessionMode, set[SessionMode]] = {
        SessionMode.IDLE: {SessionMode.RUNNING},
        SessionMode.RUNNING: {SessionMode.FINISHED},
        SessionMode.FINISHED: {SessionMode.RUNNING},
    }

    # ------------------------------------------------------------------
    # Constructor
    # ------------------------------------------------------------------

    def __init__(
        self,
        initial_mode: SessionMode = SessionMode.IDLE,
    ) -> None:
        self._mode = initial_mode
        self._previous_mode: SessionMode | None = None
        self._next_pending_mode: AgentMode = AgentMode.EXECUTE
        # Observers notified after every successful transition.  The web
        # server subscribes to push ``mode_label`` / ``permission_mode`` /
        # ``gating_editable`` to the frontend whenever the lifecycle moves.
        self._observers: list[Callable[[SessionStateMachine], None]] = []

    # ------------------------------------------------------------------
    # Observers
    # ------------------------------------------------------------------

    def add_observer(
        self, observer: Callable[[SessionStateMachine], None],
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
        permission-gating change or a plan-mode flip) when adjacent
        state that feeds the UI payload changes without a transition.
        """
        for observer in self._observers:
            observer(self)

    # ------------------------------------------------------------------
    # Mode accessors
    # ------------------------------------------------------------------

    @property
    def current_mode(self) -> SessionMode:
        """The current lifecycle state."""
        return self._mode

    @property
    def previous_mode(self) -> SessionMode | None:
        """The lifecycle state before the most recent transition."""
        return self._previous_mode

    @property
    def next_pending_mode(self) -> AgentMode:
        """The plan/execute mode the next turn starts in.

        Between turns this is the cross-turn plan intent: an unapproved
        plan leaves it ``"plan"``, so the next message continues
        planning.  During a turn it mirrors the turn's own mode, so the
        UI's label follows a mid-turn entry or approval.
        """
        return self._next_pending_mode

    @next_pending_mode.setter
    def next_pending_mode(self, mode: AgentMode) -> None:
        if mode not in (AgentMode.EXECUTE, AgentMode.PLAN):
            raise ValueError(
                f"next_pending_mode must be '{AgentMode.EXECUTE}' or "
                f"'{AgentMode.PLAN}', got {mode!r}."
            )
        self._next_pending_mode = mode

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------

    def transition(self, target: SessionMode) -> bool:
        """Attempt to transition to *target*.

        Returns ``True`` on success, ``False`` if the transition is
        invalid.  A warning is logged on invalid transitions.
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

    def begin_turn(self, *, force_plan: bool = False) -> SessionMode:
        """Enter RUNNING for a new turn.

        *force_plan* (``--plan``) overwrites the pending mode with PLAN.
        Otherwise the pending mode is left as it is — an open plan from
        the previous turn resumes, and an ordinary session starts in
        EXECUTE.  Any leftover lifecycle state is normalized first.

        Returns
        -------
        SessionMode
            The new current mode (:attr:`SessionMode.RUNNING`).
        """
        if force_plan:
            self.next_pending_mode = AgentMode.PLAN

        # FINISHED (a normal end) and RUNNING (an interrupted end)
        # leftovers normalize through IDLE before the new turn.
        if self._mode is not SessionMode.IDLE:
            self.reset()

        self.transition(SessionMode.RUNNING)
        return self._mode

    def reset(self) -> None:
        """Reset to IDLE, discarding the leftover lifecycle state.

        The pending mode is deliberately untouched: a plan left open by
        the last turn still resumes.  :meth:`SessionManager` clears it
        explicitly when the conversation changes.

        Observers are *not* notified — unlike :meth:`transition`.  This
        runs between turns, where the mode is not live.
        """
        self._mode = SessionMode.IDLE
        self._previous_mode = None

    def mark_finished(self) -> None:
        """Transition to FINISHED after a turn ends."""
        if self._mode is not SessionMode.RUNNING:
            return
        self.transition(SessionMode.FINISHED)

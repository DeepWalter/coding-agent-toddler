"""Session state machine — the lifecycle of a session's turns.

The machine tracks only whether a session is idle, running a turn, or
has finished its last turn.  It knows nothing about plan/execute mode,
gating, or todos: those belong to the agent's own long-lived state
(:class:`~toddler.agent.state.AgentState`).  The loop itself never sees
the machine.

State diagram::

    IDLE ──► begin_turn ──► RUNNING ──► mark_finished ──► FINISHED
      ▲                                                   │
      └────────────────── reset() ◄───────────────────────┘
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from enum import Enum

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
    """Manages the session's turn lifecycle.

    Parameters
    ----------
    initial_mode:
        The starting lifecycle state.  Defaults to
        :attr:`SessionMode.IDLE`.

    Usage
    -----

    .. code-block:: python

        sm = SessionStateMachine()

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

    def begin_turn(self) -> SessionMode:
        """Enter RUNNING for a new turn.

        Any leftover lifecycle state is normalized first.  The agent's
        own mode is untouched — an open plan from the previous turn
        resumes, and an ordinary conversation starts in EXECUTE.

        Returns
        -------
        SessionMode
            The new current mode (:attr:`SessionMode.RUNNING`).
        """
        # FINISHED (a normal end) and RUNNING (an interrupted end)
        # leftovers normalize through IDLE before the new turn.
        if self._mode is not SessionMode.IDLE:
            self.reset()

        self.transition(SessionMode.RUNNING)
        return self._mode

    def reset(self) -> None:
        """Reset to IDLE, discarding the leftover lifecycle state.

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

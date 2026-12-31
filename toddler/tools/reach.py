"""Path reach — the paths a tool call touches, grouped by access.

A call reports its reach once, when it is prepared: the concrete paths it
reads and writes, the dynamic tokens that could not be placed, the
working directory an incomplete analysis falls back to, and whether the
analysis is complete.  The permission policy classifies the concrete
paths and treats any unresolved token as external; the lock table turns
the same reach into read and write reservations.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = ["PathReach"]


@dataclass(frozen=True)
class PathReach:
    """The paths one call touches, split by read and write access.

    ``read`` and ``write`` are concrete paths as the tool named them;
    ``unresolved_read`` and ``unresolved_write`` hold dynamic tokens that
    could not be placed, kept on the side they were found so a lock can
    tell a dynamic read from a dynamic write.  ``cwd`` is the base an
    incomplete analysis falls back to, and ``complete`` is false when
    something could not be modeled.  :attr:`unresolved` is the union of
    both unresolved sides.
    """

    read: tuple[Path, ...] = ()
    write: tuple[Path, ...] = ()
    unresolved_read: tuple[str, ...] = ()
    unresolved_write: tuple[str, ...] = ()
    cwd: Path | None = None
    complete: bool = True

    @property
    def unresolved(self) -> tuple[str, ...]:
        """Every raw token whose reach could not be placed, in order."""
        return tuple(dict.fromkeys(
            (*self.unresolved_read, *self.unresolved_write)
        ))

    @property
    def concrete(self) -> tuple[Path, ...]:
        """All concrete paths, reads and writes combined, in order."""
        return tuple(dict.fromkeys((*self.read, *self.write)))

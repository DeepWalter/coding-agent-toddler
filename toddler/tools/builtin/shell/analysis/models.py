"""Result and intermediate types for shell command analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from toddler.tools.policy import Permission
from toddler.tools.reach import PathReach

__all__ = [
    "ShellAnalysis",
    "Word",
    "Effect",
]


@dataclass(frozen=True)
class ShellAnalysis:
    """What one shell command is understood to do.

    ``permission`` is the inherent permission, and ``reach`` is the
    command's :class:`~toddler.tools.reach.PathReach`: the concrete read
    and write paths (canonical and resolved), unresolved dynamic tokens
    by side, the resolved working directory (or the original value when
    it could not be resolved), and whether the analysis is complete.
    ``mutating`` is the analyzer's own flag — it can differ from
    ``permission.is_mutating`` for a dangerous command that does not
    actually rewrite state.  ``reason`` names the first gap in an
    incomplete analysis, and ``forbidden`` names a banned construct the
    command uses (background execution); when set, ``permission.risk``
    is :attr:`~toddler.tools.policy.RiskLevel.FORBIDDEN` and the other
    fields describe the command it would have run.
    """

    permission: Permission
    reach: PathReach
    mutating: bool
    reason: str | None = None
    forbidden: str | None = None

    @property
    def complete(self) -> bool:
        """Whether the analyzer placed every path the command touches."""
        return self.reach.complete

    @property
    def paths(self) -> tuple[Path, ...]:
        """All concrete paths touched, read or written, sorted."""
        return tuple(sorted(
            {*self.reach.read, *self.reach.write}, key=str,
        ))

    @property
    def unresolved(self) -> tuple[str, ...]:
        """Raw dynamic tokens whose reach could not be placed."""
        return self.reach.unresolved

    @property
    def cwd(self) -> Path | None:
        """The working directory the analysis resolved, if any."""
        return self.reach.cwd


@dataclass(frozen=True)
class Word:
    """One shell word after quote and escape decoding.

    ``text`` is the decoded value and ``raw`` its source spelling.
    ``dynamic`` marks runtime-dependent words (variables, brace
    expansion, substitutions); ``substitution`` marks command, process,
    arithmetic, and ANSI-C substitutions specifically.  ``glob`` records
    an unquoted glob, and ``quoted`` suppresses leading ``~`` expansion.
    """

    text: str
    raw: str
    dynamic: bool = False
    substitution: bool = False
    glob: bool = False
    quoted: bool = False


@dataclass
class Effect:
    """What a command handler reports about one simple command.

    ``read_paths`` and ``write_paths`` are the words the command touches
    on each side, resolved and recorded by the analyzer.  ``mutating``,
    ``complete``, and ``dangerous`` merge into the command's flags, with
    ``reason`` explaining an incomplete analysis.  ``mutating_known`` is
    currently unused.
    """

    read_paths: list[Word] = field(default_factory=list)
    write_paths: list[Word] = field(default_factory=list)
    mutating: bool = False
    complete: bool = True
    reason: str | None = None
    mutating_known: bool = False
    dangerous: bool = False

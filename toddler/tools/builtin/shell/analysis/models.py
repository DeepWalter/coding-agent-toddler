"""Result and intermediate types for shell command analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from toddler.tools.policy import Permission

__all__ = [
    "ShellAnalysis",
    "Word",
    "Effect",
]


@dataclass(frozen=True)
class ShellAnalysis:
    """What one shell command is understood to do.

    ``paths`` are the canonical resolved paths the command touches and
    are exhaustive only when ``complete`` is true; otherwise ``reason``
    names the first gap.  ``unresolved`` holds raw dynamic tokens that
    could not be resolved to concrete paths.  ``cwd`` is the resolved
    working directory, or the original value if it could not be resolved.
    ``forbidden`` names a banned construct the command uses (background
    execution); when set, ``permission`` is
    :attr:`~toddler.tools.policy.Permission.SHELL_FORBIDDEN` and the
    other fields describe the command it would have run.
    """

    permission: Permission
    mutating: bool
    complete: bool
    paths: tuple[Path, ...]
    unresolved: tuple[str, ...] = ()
    cwd: Path | None = None
    reason: str | None = None
    forbidden: str | None = None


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

    ``paths`` are words the command touches, resolved and recorded by
    the analyzer.  ``mutating``, ``complete``, and ``dangerous`` merge
    into the command's flags, with ``reason`` explaining an incomplete
    analysis.  ``mutating_known`` is currently unused.
    """

    paths: list[Word] = field(default_factory=list)
    mutating: bool = False
    complete: bool = True
    reason: str | None = None
    mutating_known: bool = False
    dangerous: bool = False

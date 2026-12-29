"""Shell command analysis backed by tree-sitter-bash.

The analyzer turns one shell command string into a :class:`ShellAnalysis`:
inherent permission (action and risk), whether the command mutates,
the canonical resolved paths it touches, and whether the analysis is
complete enough to treat those paths as exhaustive.  Parsing gives structure;
a small command table decides what each command touches.  Anything unmodeled or
dynamic is incomplete and falls back to the working directory as a guard.
"""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.analyzer import (
    analyze_shell_command,
    classify_command,
    parse_shell,
)
from toddler.tools.builtin.shell.analysis.models import ShellAnalysis

__all__ = [
    "ShellAnalysis",
    "analyze_shell_command",
    "classify_command",
    "parse_shell",
]

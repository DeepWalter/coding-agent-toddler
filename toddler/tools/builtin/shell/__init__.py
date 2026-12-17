"""Shell tool — command parsing, classification, scope, and execution."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis import (
    ShellAnalysis,
    analyze_shell_command,
    classify_command,
    parse_shell,
)
from toddler.tools.builtin.shell.tool import Shell

__all__ = [
    "Shell",
    "ShellAnalysis",
    "analyze_shell_command",
    "classify_command",
    "parse_shell",
]

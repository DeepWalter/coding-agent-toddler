"""Per-command environment and contract for command handlers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.paths import (
    absolute_path,
    resolve_text,
)

__all__ = [
    "HandlerContext",
    "Handler",
]


@dataclass(frozen=True)
class HandlerContext:
    """The working directory a handler resolves relative paths against."""

    cwd: Path | None

    def absolute_path(self, text: str, *, expand_tilde: bool) -> Path | None:
        return absolute_path(
            text, cwd=self.cwd, expand_tilde=expand_tilde,
        )

    def resolve_text(self, text: str, *, base: Path | None) -> Path | None:
        return resolve_text(text, base=base)


Handler = Callable[[str, list[Word], HandlerContext], Effect]

"""Command handler dispatch for shell analysis."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.handlers import (
    awk,
    fallback,
    git,
    interpreter,
    read,
    sed,
    write,
)
from toddler.tools.builtin.shell.analysis.handlers.context import (
    Handler,
    HandlerContext,
)
from toddler.tools.builtin.shell.analysis.models import Effect, Word

__all__ = [
    "HandlerContext",
    "effect_for",
]

_HANDLERS: dict[str, Handler] = {}
for _module in (read, write, sed, awk, git, interpreter):
    _HANDLERS.update(_module.HANDLERS)


def effect_for(
    base: str, words: list[Word], ctx: HandlerContext,
) -> Effect:
    """Analyze one simple command with its registered handler."""
    handler = _HANDLERS.get(base)
    if handler is not None:
        return handler(base, words, ctx)
    return fallback.generic_effect(base, words, ctx)

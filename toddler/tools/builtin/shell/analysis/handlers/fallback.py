"""Fallback handler for commands without a modeled handler."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.handlers.context import HandlerContext
from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.options import parse_options
from toddler.tools.builtin.shell.analysis.paths import looks_like_path

__all__ = ["generic_effect"]


def generic_effect(
    base: str, words: list[Word], ctx: HandlerContext,
) -> Effect:
    effect = Effect(complete=False, reason=f"unsupported {base}")
    effect.mutating = True
    effect.mutating_known = True
    operands, _values, _unknown = parse_options(words)
    if base in {"grep", "egrep", "fgrep", "sed", "awk"}:
        operands = operands[1:]
    for word in operands:
        if word.dynamic or looks_like_path(word, ctx.cwd):
            effect.write_paths.append(word)
    return effect

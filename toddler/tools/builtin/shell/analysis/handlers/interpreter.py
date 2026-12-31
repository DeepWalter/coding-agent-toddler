"""Python/node interpreter handlers."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.handlers.context import (
    Handler,
    HandlerContext,
)
from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.paths import looks_like_path
from toddler.tools.builtin.shell.analysis.rules import is_executing_script

__all__ = ["HANDLERS"]


def _handle_interpreter(
    _base: str, words: list[Word], ctx: HandlerContext,
) -> Effect:
    args = [word.raw if word.dynamic else word.text for word in words]
    if not is_executing_script(args):
        return Effect(mutating=False, complete=True)
    effect = Effect(mutating=True, mutating_known=True, complete=False)
    effect.reason = "interpreter execution"
    for word in words:
        if word.dynamic or looks_like_path(word, ctx.cwd):
            effect.write_paths.append(word)
    return effect


HANDLERS: dict[str, Handler] = {
    "python": _handle_interpreter,
    "python3": _handle_interpreter,
    "node": _handle_interpreter,
}

"""awk command handler: programs are opaque and may write."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.handlers.context import (
    Handler,
    HandlerContext,
)
from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.words import literal_word

__all__ = ["HANDLERS"]


def _handle_awk(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:  # noqa: C901
    effect = Effect(mutating=True, complete=False, reason="awk program")
    program_seen = False
    script_file_seen = False
    index = 0
    while index < len(words):
        word = words[index]
        if word.dynamic:
            effect.write_paths.append(word)
            index += 1
            continue
        text = word.text
        if text == "-" or not text.startswith("-"):
            if not program_seen and not script_file_seen:
                program_seen = True
            else:
                effect.write_paths.append(word)
            index += 1
            continue
        if text.startswith("--"):
            name, separator, value = text.partition("=")
            if name == "--file":
                script_file_seen = True
                if separator:
                    effect.write_paths.append(literal_word(value))
                elif index + 1 < len(words):
                    index += 1
                    effect.write_paths.append(words[index])
            elif (
                name in ("--field-separator", "--assign")
                and not separator
                and index + 1 < len(words)
            ):
                index += 1
            index += 1
            continue
        cluster = text[1:]
        char = cluster[0] if cluster else ""
        if char in ("F", "v"):
            if len(cluster) > 1:
                pass
            elif index + 1 < len(words):
                index += 1
        elif char == "f":
            script_file_seen = True
            remainder = cluster[1:]
            if remainder:
                effect.write_paths.append(literal_word(remainder))
            elif index + 1 < len(words):
                index += 1
                effect.write_paths.append(words[index])
        index += 1
    return effect


HANDLERS: dict[str, Handler] = {
    "awk": _handle_awk,
}

"""Option parsing helpers shared by command handlers."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.models import Word
from toddler.tools.builtin.shell.analysis.words import literal_word

__all__ = [
    "parse_options",
    "operands_without_stdin",
]


def parse_options(
    args: list[Word],
    *,
    short_flags: set[str] = frozenset(),
    long_flags: set[str] = frozenset(),
    short_values: set[str] = frozenset(),
    long_values: set[str] = frozenset(),
) -> tuple[list[Word], list[tuple[str, Word]], bool]:
    """Split args into operands, option values, and an unknown-flag flag."""
    operands: list[Word] = []
    values: list[tuple[str, Word]] = []
    unknown = False
    options_done = False
    index = 0
    while index < len(args):
        word = args[index]
        if options_done or word.dynamic:
            operands.append(word)
            index += 1
            continue
        text = word.text
        if text == "--":
            options_done = True
            index += 1
            continue
        if text == "-" or not text.startswith("-"):
            operands.append(word)
            index += 1
            continue
        if text.startswith("--"):
            name, separator, value = text.partition("=")
            if name in long_values:
                if separator:
                    values.append((name, literal_word(value)))
                elif index + 1 < len(args):
                    values.append((name, args[index + 1]))
                    index += 1
                else:
                    unknown = True
            elif name in long_flags:
                if separator:
                    unknown = True
            else:
                unknown = True
            index += 1
            continue

        cluster = text[1:]
        position = 0
        while position < len(cluster):
            char = cluster[position]
            if char in short_flags:
                position += 1
                continue
            if char in short_values:
                if position + 1 < len(cluster):
                    values.append(
                        (f"-{char}", literal_word(cluster[position + 1:])),
                    )
                    position = len(cluster)
                elif index + 1 < len(args):
                    values.append((f"-{char}", args[index + 1]))
                    index += 1
                else:
                    unknown = True
                break
            unknown = True
            position += 1
        index += 1
    return operands, values, unknown


def operands_without_stdin(operands: list[Word]) -> list[Word]:
    return [
        word for word in operands
        if not (not word.dynamic and word.text == "-")
    ]

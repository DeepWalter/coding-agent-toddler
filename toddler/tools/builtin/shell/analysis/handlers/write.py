"""Bounded mutating command handlers."""

from __future__ import annotations

from toddler.tools.builtin.shell.analysis.handlers.context import (
    Handler,
    HandlerContext,
)
from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.options import (
    operands_without_stdin,
    parse_options,
)

__all__ = ["HANDLERS"]


def _write_simple(
    base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    if base == "rm":
        short_flags, long_flags = set("fiIrRvd"), {
            "--force", "--interactive", "--recursive", "--dir",
            "--verbose", "--one-file-system", "--preserve-root",
            "--no-preserve-root",
        }
        short_values: set[str] = set()
        long_values: set[str] = set()
        path_values: set[str] = set()
    elif base == "rmdir":
        short_flags, long_flags = set("pv"), {
            "--parents", "--verbose", "--ignore-fail-on-non-empty",
        }
        short_values, long_values, path_values = set(), set(), set()
    elif base == "mkdir":
        short_flags, long_flags = set("pv"), {"--parents", "--verbose"}
        short_values, long_values = {"m"}, {"--mode"}
        path_values = set()
    elif base == "touch":
        short_flags, long_flags = set("acfhm"), {
            "--no-create", "--no-dereference",
        }
        short_values, long_values = {"r", "d", "t"}, {
            "--reference", "--date", "--time",
        }
        path_values = {"-r", "--reference"}
    elif base == "tee":
        short_flags, long_flags = set("aip"), {
            "--append", "--ignore-interrupts",
        }
        short_values, long_values = set(), {"--output-error"}
        path_values = set()
    else:  # truncate
        short_flags, long_flags = set("co"), {
            "--no-create", "--io-blocks",
        }
        short_values, long_values = {"s", "r"}, {
            "--size", "--reference",
        }
        path_values = {"-r", "--reference"}

    operands, values, unknown = parse_options(
        words,
        short_flags=short_flags,
        long_flags=long_flags,
        short_values=short_values,
        long_values=long_values,
    )
    effect = Effect(
        mutating=True,
        mutating_known=True,
        complete=not unknown,
    )
    if unknown:
        effect.reason = "unknown option"
    for name, word in values:
        if name in path_values:
            effect.read_paths.append(word)
    operands = operands_without_stdin(operands)
    if not operands:
        effect.complete = False
        effect.reason = "missing target operand"
    effect.write_paths.extend(operands)
    if base == "tee" and not operands:
        effect.mutating = False
        effect.mutating_known = True
    return effect


def _transfer(
    base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    if base in ("cp", "mv"):
        short_flags = set("afinprRuvdHLPTlsb")
        long_flags = {
            "--archive", "--force", "--interactive", "--no-clobber",
            "--preserve", "--recursive", "--verbose", "--update",
            "--no-dereference", "--dereference", "--no-target-directory",
            "--symbolic-link", "--link", "--backup",
        }
    else:
        short_flags = set("sfnviTLPdb")
        long_flags = {
            "--symbolic", "--force", "--no-dereference", "--verbose",
            "--interactive", "--no-target-directory", "--backup",
        }
    operands, values, unknown = parse_options(
        words,
        short_flags=short_flags,
        long_flags=long_flags,
        short_values={"t", "S"},
        long_values={"--target-directory", "--suffix"},
    )
    effect = Effect(
        mutating=True,
        mutating_known=True,
        complete=not unknown,
    )
    if unknown:
        effect.reason = "unknown option"
    target_directory: Word | None = None
    for name, value in values:
        if name in ("-t", "--target-directory"):
            target_directory = value
    operands = operands_without_stdin(operands)
    if target_directory is not None:
        destinations = [target_directory]
        sources = operands
        if not operands:
            effect.complete = False
            effect.reason = "missing source operand"
    elif len(operands) >= 2:
        destinations = [operands[-1]]
        sources = operands[:-1]
    else:
        destinations = []
        sources = operands
        effect.complete = False
        effect.reason = "missing destination operand"
    if base == "mv":
        # Moving removes the source entry as well as writing the
        # destination, so both sides are written.
        effect.write_paths.extend(sources)
    else:
        effect.read_paths.extend(sources)
    effect.write_paths.extend(destinations)
    return effect


HANDLERS: dict[str, Handler] = {
    "rm": _write_simple,
    "rmdir": _write_simple,
    "mkdir": _write_simple,
    "touch": _write_simple,
    "tee": _write_simple,
    "truncate": _write_simple,
    "cp": _transfer,
    "mv": _transfer,
    "ln": _transfer,
}

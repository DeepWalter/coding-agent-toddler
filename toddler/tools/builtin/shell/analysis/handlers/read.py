"""Read-only and no-file command handlers."""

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

_NO_FILE_COMMANDS: set[str] = {
    "echo", "printf", "pwd", "whoami", "id", "groups", "uname",
    "hostname", "date", "uptime", "ps", "top", "htop", "pgrep",
    "pidof", "ifconfig", "ip", "netstat", "ss", "ping", "true",
    "false", "basename", "dirname",
}


def _read_simple(
    words: list[Word],
    *,
    short_flags: set[str] = frozenset(),
    long_flags: set[str] = frozenset(),
    short_values: set[str] = frozenset(),
    long_values: set[str] = frozenset(),
    path_value_options: set[str] = frozenset(),
) -> Effect:
    operands, values, unknown = parse_options(
        words,
        short_flags=short_flags,
        long_flags=long_flags,
        short_values=short_values,
        long_values=long_values,
    )
    effect = Effect(complete=not unknown)
    if unknown:
        effect.reason = "unknown option"
    for name, word in values:
        if name in path_value_options:
            effect.read_paths.append(word)
    effect.read_paths.extend(operands_without_stdin(operands))
    return effect


def _handle_cat(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    return _read_simple(
        words,
        short_flags=set("AbEEnstTuv"),
        long_flags={
            "--show-all", "--number-nonblank", "--show-ends",
            "--number", "--squeeze-blank", "--show-tabs",
            "--show-nonprinting",
        },
    )


def _handle_head_tail(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    return _read_simple(
        words,
        short_flags=set("qvfF"),
        long_flags={
            "--quiet", "--silent", "--verbose", "--follow",
            "--retry", "--zero-terminated", "--null",
        },
        short_values={"n", "c"},
        long_values={"--lines", "--bytes"},
    )


def _handle_wc(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    return _read_simple(
        words,
        short_flags=set("cmlLw"),
        long_flags={
            "--bytes", "--chars", "--lines", "--max-line-length",
            "--words",
        },
        long_values={"--files0-from"},
        path_value_options={"--files0-from"},
    )


def _handle_ls(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    effect = _read_simple(
        words,
        short_flags=set("aAdfFghilmnopqrstuUx1S"),
        long_flags={
            "--all", "--almost-all", "--directory", "--classify",
            "--full-time", "--group-directories-first", "--human-readable",
            "--inode", "--numeric-uid-gid", "--reverse", "--recursive",
            "--size", "--literal", "--vertical",
        },
        short_values=set("ITw"),
        long_values={
            "--ignore", "--tabsize", "--width", "--format", "--sort",
            "--time", "--color", "--block-size", "--hide",
        },
    )
    if effect.complete and not effect.read_paths:
        effect.read_paths.append(Word(text=".", raw=".", quoted=True))
    return effect


def _handle_grep(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    short_flags = set("EFGPivwxclLnhHqsrRoabIuzZy")
    short_values = set("efmABCdD")
    long_flags = {
        "--extended-regexp", "--fixed-strings", "--basic-regexp",
        "--perl-regexp", "--ignore-case", "--invert-match",
        "--word-regexp", "--line-regexp", "--count",
        "--files-with-matches", "--files-without-match",
        "--line-number", "--no-filename", "--with-filename",
        "--quiet", "--silent", "--no-messages", "--recursive",
        "--dereference-recursive", "--only-matching", "--text",
        "--byte-offset", "--line-buffered", "--null", "--null-data",
    }
    long_values = {
        "--regexp", "--file", "--max-count", "--after-context",
        "--before-context", "--context", "--directories",
        "--devices", "--include", "--exclude", "--exclude-dir",
        "--label", "--color", "--colour",
    }
    operands, values, unknown = parse_options(
        words,
        short_flags=short_flags,
        long_flags=long_flags,
        short_values=short_values,
        long_values=long_values,
    )
    effect = Effect(complete=not unknown)
    if unknown:
        effect.reason = "unknown option"
    pattern_supplied = False
    recursive = any(
        not word.dynamic
        and (
            (
                word.text.startswith("-")
                and not word.text.startswith("--")
                and ("r" in word.text[1:] or "R" in word.text[1:])
            )
            or word.text in {
                "--recursive", "--dereference-recursive",
            }
        )
        for word in words
    )
    for name, value in values:
        if name in ("-e", "--regexp"):
            pattern_supplied = True
        elif name in ("-f", "--file"):
            pattern_supplied = True
            effect.read_paths.append(value)
    if not pattern_supplied and operands:
        operands = operands[1:]
    operands = operands_without_stdin(operands)
    effect.read_paths.extend(operands)
    if recursive and not operands:
        effect.read_paths.append(Word(text=".", raw=".", quoted=True))
    return effect


def _handle_find(
    _base: str, words: list[Word], _ctx: HandlerContext,
) -> Effect:
    effect = Effect()
    index = 0
    roots: list[Word] = []
    while index < len(words):
        word = words[index]
        if word.dynamic:
            roots.append(word)
            index += 1
            continue
        text = word.text
        if text in ("-H", "-L", "-P"):
            index += 1
            continue
        if text in ("-D", "-O"):
            index += 2
            continue
        if text.startswith("-") or text in ("!", "(", ")"):
            break
        roots.append(word)
        index += 1
    if not roots:
        roots = [Word(text=".", raw=".", quoted=True)]

    read_with_value = {
        "-name", "-iname", "-path", "-ipath", "-regex", "-iregex",
        "-type", "-maxdepth", "-mindepth", "-newer", "-mtime",
        "-mmin", "-size", "-user", "-group", "-perm", "-links",
        "-inum", "-samefile", "-printf", "-fstype", "-uid", "-gid",
        "-used", "-anewer", "-cnewer", "-atime", "-ctime",
    }
    read_flags = {
        "-print", "-print0", "-ls", "-quit", "-true", "-false",
        "-depth", "-mount", "-xdev", "-follow", "-daystart",
        "-empty", "-readable", "-writable", "-executable",
        "-a", "-and", "-o", "-or", "-not", "!",
    }
    mutating_ops = {
        "-delete", "-exec", "-execdir", "-ok", "-okdir",
        "-fprint", "-fprint0", "-fprintf", "-fls",
    }
    while index < len(words):
        word = words[index]
        text = word.raw if word.dynamic else word.text
        if word.dynamic:
            effect.complete = False
            effect.reason = "dynamic find expression"
            effect.mutating = True
            effect.mutating_known = True
            index += 1
            continue
        if text in mutating_ops:
            effect.mutating = True
            effect.mutating_known = True
            effect.complete = False
            effect.reason = f"unsupported find action {text}"
            index += 1
            continue
        if text in read_with_value:
            index += 2
            continue
        if text in read_flags or text in ("(", ")"):
            index += 1
            continue
        if text.startswith("-"):
            effect.complete = False
            effect.reason = f"unsupported find expression {text}"
            index += 1
            continue
        index += 1
    # ``find`` reads under its roots, except when a mutating action
    # (``-delete``, ``-exec``) may rewrite them; then the roots are
    # write-locked conservatively.
    if effect.mutating:
        effect.write_paths.extend(roots)
    else:
        effect.read_paths.extend(roots)
    return effect


def _handle_no_file(
    _base: str, _words: list[Word], _ctx: HandlerContext,
) -> Effect:
    return Effect(mutating=False)


HANDLERS: dict[str, Handler] = {
    "cat": _handle_cat,
    "head": _handle_head_tail,
    "tail": _handle_head_tail,
    "wc": _handle_wc,
    "ls": _handle_ls,
    "grep": _handle_grep,
    "egrep": _handle_grep,
    "fgrep": _handle_grep,
    "find": _handle_find,
    **dict.fromkeys(_NO_FILE_COMMANDS, _handle_no_file),
}

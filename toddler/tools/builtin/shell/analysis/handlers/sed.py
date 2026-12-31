"""sed command handler and script scanner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from toddler.tools.builtin.shell.analysis.handlers.context import (
    Handler,
    HandlerContext,
)
from toddler.tools.builtin.shell.analysis.models import Effect, Word
from toddler.tools.builtin.shell.analysis.options import operands_without_stdin
from toddler.tools.builtin.shell.analysis.words import (
    literal_word,
    sed_literal_word,
)

__all__ = ["HANDLERS"]

_SED_SCRIPT_MAX_BYTES = 64 * 1024
_SED_LONG_FLAGS = {
    "--quiet", "--silent", "--debug", "--posix", "--regexp-extended",
    "--separate", "--sandbox", "--unbuffered", "--null-data",
    "--zero-terminated", "--follow-symlinks", "--binary", "--help",
    "--version",
}
_SED_SHORT_FLAGS = set("nErsuzbaH")
_SED_SIMPLE_COMMANDS = frozenset("dDgGhHnNpPxzF=")


@dataclass(frozen=True)
class _SedScriptReport:
    """Files and execution a sed script adds to its input operands."""

    write_files: tuple[str, ...] = ()
    read_files: tuple[str, ...] = ()
    complete: bool = True
    reason: str | None = None


class _SedScriptScanner:
    """Find the extra files a sed script names.

    The scanner walks sed commands without evaluating them: ``w``/``W`` and
    ``s///w`` targets are writes, ``r``/``R`` targets are reads, and ``e``
    is opaque execution.  Anything it cannot parse marks the report
    incomplete instead of guessing.
    """

    def __init__(self, script: str) -> None:
        self._script = script
        self._length = len(script)
        self._index = 0
        self._write: list[str] = []
        self._read: list[str] = []
        self._complete = True
        self._reason: str | None = None
        self._blocks = 0

    def scan(self) -> _SedScriptReport:
        while self._complete:
            self._skip_separators()
            if self._index >= self._length:
                break
            if self._peek() == "#":
                self._skip_comment()
                continue
            if not self._parse_addresses():
                break
            self._skip_inline_space()
            if self._peek() == "!":
                self._index += 1
                self._skip_inline_space()
            if self._index >= self._length:
                self._fail("sed: missing command")
                break
            command = self._script[self._index]
            self._index += 1
            if not self._parse_command(command):
                break
        if self._complete and self._blocks:
            self._fail("sed: unclosed block")
        return _SedScriptReport(
            write_files=tuple(self._write),
            read_files=tuple(self._read),
            complete=self._complete,
            reason=self._reason,
        )

    # ------------------------------------------------------------------
    # Low-level helpers
    # ------------------------------------------------------------------

    def _peek(self, offset: int = 0) -> str | None:
        index = self._index + offset
        if index < self._length:
            return self._script[index]
        return None

    def _fail(self, reason: str) -> None:
        self._complete = False
        if self._reason is None:
            self._reason = reason

    @staticmethod
    def _is_digit(char: str | None) -> bool:
        return char is not None and "0" <= char <= "9"

    def _skip_inline_space(self) -> None:
        while self._peek() in (" ", "\t", "\r"):
            self._index += 1

    def _skip_separators(self) -> None:
        while self._peek() in (" ", "\t", "\r", "\n", ";"):
            self._index += 1

    def _skip_comment(self) -> None:
        while self._peek() not in ("\n", None):
            self._index += 1

    def _consume_digits(self) -> bool:
        start = self._index
        while self._is_digit(self._peek()):
            self._index += 1
        return self._index > start

    def _rest_of_line(self) -> str:
        start = self._index
        while self._peek() not in ("\n", None):
            self._index += 1
        return self._script[start:self._index]

    def _read_filename(self) -> str:
        return self._rest_of_line().strip()

    # ------------------------------------------------------------------
    # Addresses
    # ------------------------------------------------------------------

    def _parse_addresses(self) -> bool:
        char = self._peek()
        if char not in ("$", "/", "\\") and not self._is_digit(char):
            return True
        if not self._parse_address(allow_offset=False):
            return False
        self._skip_inline_space()
        if self._peek() == ",":
            self._index += 1
            self._skip_inline_space()
            if not self._parse_address(allow_offset=True):
                self._fail("sed: malformed address range")
                return False
        return True

    def _parse_address(self, *, allow_offset: bool) -> bool:  # noqa: C901
        char = self._peek()
        if char == "$":
            self._index += 1
            return True
        if self._is_digit(char):
            self._consume_digits()
            if self._peek() == "~":
                self._index += 1
                if not self._consume_digits():
                    self._fail("sed: malformed address")
                    return False
            return True
        if allow_offset and char in ("+", "~"):
            self._index += 1
            if not self._consume_digits():
                self._fail("sed: malformed address")
                return False
            return True
        if char == "/":
            self._index += 1
            if not self._skip_delimited("/", brackets=True):
                return False
            self._consume_address_flags()
            return True
        if char == "\\":
            self._index += 1
            delimiter = self._peek()
            if delimiter is None or delimiter in ("\n", "\\"):
                self._fail("sed: malformed address")
                return False
            self._index += 1
            if not self._skip_delimited(delimiter, brackets=True):
                return False
            self._consume_address_flags()
            return True
        self._fail("sed: malformed address")
        return False

    def _consume_address_flags(self) -> None:
        while self._peek() in ("I", "M"):
            self._index += 1

    # ------------------------------------------------------------------
    # Delimited expressions
    # ------------------------------------------------------------------

    def _skip_delimited(self, delimiter: str, *, brackets: bool) -> bool:
        while self._index < self._length:
            char = self._script[self._index]
            if char == "\\":
                self._index += 1
                if self._index < self._length:
                    self._index += 1
                continue
            if brackets and char == "[":
                if not self._skip_bracket():
                    self._fail("sed: malformed bracket expression")
                    return False
                continue
            if char == delimiter:
                self._index += 1
                return True
            self._index += 1
        self._fail("sed: unterminated expression")
        return False

    def _skip_bracket(self) -> bool:
        """Consume a bracket expression at ``[``; leave the index if bad."""
        index = self._index + 1
        if index < self._length and self._script[index] == "^":
            index += 1
        if index < self._length and self._script[index] == "]":
            index += 1
        while index < self._length:
            char = self._script[index]
            if char == "[" and index + 1 < self._length and self._script[index + 1] in ":.=":
                kind = self._script[index + 1]
                closing = kind + "]"
                found = self._script.find(closing, index + 2)
                if found == -1:
                    return False
                index = found + 2
                continue
            if char == "]":
                self._index = index + 1
                return True
            if char == "\n":
                return False
            index += 1
        return False

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def _parse_command(self, command: str) -> bool:  # noqa: C901
        if command in _SED_SIMPLE_COMMANDS:
            return True
        if command == "{":
            self._blocks += 1
            return True
        if command == "}":
            if self._blocks == 0:
                self._fail("sed: unexpected closing brace")
                return False
            self._blocks -= 1
            return True
        if command in (":", "b", "t", "T", "v"):
            self._skip_label()
            return True
        if command in ("a", "i", "c"):
            self._skip_text()
            return True
        if command in ("q", "Q", "l"):
            self._skip_inline_space()
            self._consume_digits()
            return True
        if command == "e":
            self._rest_of_line()
            self._fail("sed execute command")
            return True
        if command in ("r", "R"):
            filename = self._read_filename()
            if filename:
                self._read.append(filename)
            return True
        if command in ("w", "W"):
            filename = self._read_filename()
            if not filename:
                self._fail("sed: missing write target")
                return False
            self._write.append(filename)
            return True
        if command == "s":
            return self._parse_substitute()
        if command == "y":
            return self._parse_transliterate()
        self._fail(f"sed: unsupported command {command!r}")
        return False

    def _skip_label(self) -> None:
        while self._peek() not in (";", "\n", None):
            self._index += 1

    def _skip_text(self) -> None:
        """Skip the text argument of ``a``/``i``/``c``."""
        self._skip_inline_space()
        if self._peek() == "\\" and self._peek(1) in ("\n", None):
            self._index += 1
            if self._peek() == "\n":
                self._index += 1
        while self._index < self._length:
            start = self._index
            while self._index < self._length and self._script[self._index] != "\n":
                self._index += 1
            line = self._script[start:self._index]
            continued = self._ends_with_odd_backslashes(line)
            if self._index < self._length:
                self._index += 1
            if not continued:
                return

    @staticmethod
    def _ends_with_odd_backslashes(line: str) -> bool:
        count = 0
        for char in reversed(line):
            if char != "\\":
                break
            count += 1
        return count % 2 == 1

    def _check_command_end(self) -> bool:
        char = self._peek()
        if char is None or char in " \t\r\n;}":
            return True
        self._fail(f"sed: unexpected character {char!r}")
        return False

    def _parse_substitute(self) -> bool:
        delimiter = self._peek()
        if delimiter is None or delimiter in ("\n", "\\"):
            self._fail("sed: malformed substitution")
            return False
        self._index += 1
        if not self._skip_delimited(delimiter, brackets=True):
            return False
        if not self._skip_delimited(delimiter, brackets=False):
            return False
        while self._index < self._length:
            char = self._script[self._index]
            if char in "gpiImM":
                self._index += 1
                continue
            if char == "e":
                self._index += 1
                self._fail("sed execute command")
                continue
            if self._is_digit(char):
                self._consume_digits()
                continue
            if char == "w":
                self._index += 1
                filename = self._read_filename()
                if not filename:
                    self._fail("sed: missing write target")
                    return False
                self._write.append(filename)
                return True
            break
        return self._check_command_end()

    def _parse_transliterate(self) -> bool:
        delimiter = self._peek()
        if delimiter is None or delimiter in ("\n", "\\"):
            self._fail("sed: malformed transliteration")
            return False
        self._index += 1
        if not self._skip_delimited(delimiter, brackets=False):
            return False
        if not self._skip_delimited(delimiter, brackets=False):
            return False
        return self._check_command_end()


def _scan_sed_script(script: str) -> _SedScriptReport:
    return _SedScriptScanner(script).scan()


def _handle_sed(
    _base: str, words: list[Word], ctx: HandlerContext,
) -> Effect:  # noqa: C901
    effect = Effect()
    inline_scripts: list[Word] = []
    script_files: list[Word] = []
    positionals: list[Word] = []
    in_place = False
    suffix = ""
    unknown = False
    no_script_needed = False
    saw_script_flag = False

    index = 0
    options_done = False
    while index < len(words):
        word = words[index]
        index += 1
        if options_done or word.dynamic:
            positionals.append(word)
            continue
        text = word.text
        if text == "--":
            options_done = True
            continue
        if text == "-" or not text.startswith("-"):
            positionals.append(word)
            continue
        if text.startswith("--"):
            name, separator, value = text.partition("=")
            if name == "--expression":
                saw_script_flag = True
                if separator:
                    inline_scripts.append(literal_word(value))
                elif index < len(words):
                    inline_scripts.append(words[index])
                    index += 1
                else:
                    unknown = True
            elif name == "--file":
                saw_script_flag = True
                if separator:
                    script_files.append(literal_word(value))
                elif index < len(words):
                    script_files.append(words[index])
                    index += 1
                else:
                    unknown = True
            elif name == "--in-place":
                in_place = True
                suffix = value if separator else ""
                # BSD sed takes a separate extension argument; the
                # empty-string form is how it spells "no backup".
                if (
                    not separator
                    and index < len(words)
                    and not words[index].dynamic
                    and words[index].text == ""
                ):
                    index += 1
            elif name == "--line-length":
                if not separator:
                    if index < len(words):
                        index += 1
                    else:
                        unknown = True
            elif name in _SED_LONG_FLAGS:
                if name in ("--help", "--version"):
                    no_script_needed = True
                if separator:
                    unknown = True
            else:
                unknown = True
            continue

        cluster = text[1:]
        position = 0
        while position < len(cluster):
            char = cluster[position]
            if char in _SED_SHORT_FLAGS:
                position += 1
                continue
            if char == "i":
                in_place = True
                suffix = cluster[position + 1:]
                if not suffix:
                    suffix, index = _bsd_in_place_suffix(
                        words, index, saw_script_flag,
                    )
                position = len(cluster)
                break
            if char in ("e", "f"):
                saw_script_flag = True
                remainder = cluster[position + 1:]
                value_word: Word | None = None
                if remainder:
                    value_word = literal_word(remainder)
                elif index < len(words):
                    value_word = words[index]
                    index += 1
                else:
                    unknown = True
                if value_word is not None:
                    if char == "e":
                        inline_scripts.append(value_word)
                    else:
                        script_files.append(value_word)
                position = len(cluster)
                break
            if char == "l":
                remainder = cluster[position + 1:]
                if remainder.isdigit():
                    position = len(cluster)
                    break
                if not remainder:
                    next_word = words[index] if index < len(words) else None
                    if (
                        next_word is not None
                        and not next_word.dynamic
                        and next_word.text.isdigit()
                    ):
                        index += 1
                    position = len(cluster)
                    break
                # BSD sed's -l takes no argument.
                position += 1
                continue

            unknown = True
            position += 1

    if not saw_script_flag and positionals:
        inline_scripts.append(positionals.pop(0))
    operands = operands_without_stdin(positionals)

    if unknown:
        _sed_incomplete(effect, "unknown option")
    if not inline_scripts and not script_files and not no_script_needed:
        _sed_incomplete(effect, "missing sed script")

    for script in inline_scripts:
        if script.dynamic:
            effect.read_paths.append(script)
            _sed_incomplete(
                effect, "dynamic sed script", dangerous=True,
            )
            continue
        if script.glob:
            _sed_incomplete(
                effect, "glob sed script", dangerous=True,
            )
            continue
        _apply_sed_report(effect, _scan_sed_script(script.text))

    for script_file in script_files:
        effect.read_paths.append(script_file)
        if script_file.dynamic:
            _sed_incomplete(
                effect, "dynamic sed script file", dangerous=True,
            )
            continue
        if script_file.glob:
            _sed_incomplete(
                effect, "glob sed script file", dangerous=True,
            )
            continue
        path = ctx.absolute_path(
            script_file.text, expand_tilde=not script_file.quoted,
        )
        if path is None:
            _sed_incomplete(
                effect, "unresolved sed script file", dangerous=True,
            )
            continue
        source = _read_sed_script(path)
        if source is None:
            _sed_incomplete(
                effect, "unreadable sed script file", dangerous=True,
            )
            continue
        _apply_sed_report(effect, _scan_sed_script(source))

    if in_place:
        effect.write_paths.extend(operands)
        effect.mutating = True
        if not operands:
            _sed_incomplete(effect, "missing sed input file")
        elif suffix:
            if "/" in suffix or "*" in suffix:
                _sed_incomplete(
                    effect, "unsupported in-place suffix", dangerous=True,
                )
            else:
                for operand in operands:
                    if (
                        operand.dynamic
                        or operand.glob
                        or not operand.text
                    ):
                        continue
                    effect.write_paths.append(
                        Word(
                            text=operand.text + suffix,
                            raw=operand.raw + suffix,
                            quoted=operand.quoted,
                        )
                    )
    else:
        effect.read_paths.extend(operands)
    return effect


def _bsd_in_place_suffix(
    words: list[Word],
    index: int,
    script_seen: bool,
) -> tuple[str, int]:
    """Consume a BSD sed ``-i extension`` operand when unambiguous.

    BSD sed requires the extension as a separate argument; GNU sed
    takes an optional attached suffix and leaves the next word alone.
    The empty string (``-i ''``) is always the BSD spelling.  A
    non-empty word is only taken as the extension when no script has
    been seen yet, it does not scan as a sed script, and the word
    after it does.
    """
    if index >= len(words):
        return "", index
    candidate = words[index]
    if candidate.dynamic:
        return "", index
    if candidate.text == "":
        return "", index + 1
    if script_seen or candidate.text.startswith("-"):
        return "", index
    following = index + 1
    if following >= len(words):
        return "", index
    script = words[following]
    if script.dynamic:
        return "", index
    if _scan_sed_script(candidate.text).complete:
        return "", index
    if not _scan_sed_script(script.text).complete:
        return "", index
    return candidate.text, following


def _sed_incomplete(
    effect: Effect,
    reason: str,
    *,
    dangerous: bool = False,
) -> None:
    effect.complete = False
    if effect.reason is None:
        effect.reason = reason
    if dangerous:
        effect.dangerous = True
        effect.mutating = True


def _apply_sed_report(
    effect: Effect, report: _SedScriptReport,
) -> None:
    for name in report.read_files:
        effect.read_paths.append(sed_literal_word(name))
    for name in report.write_files:
        effect.write_paths.append(sed_literal_word(name))
        effect.mutating = True
    if not report.complete:
        _sed_incomplete(
            effect, report.reason or "sed script", dangerous=True,
        )


def _read_sed_script(path: Path) -> str | None:
    try:
        if path.stat().st_size > _SED_SCRIPT_MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


HANDLERS: dict[str, Handler] = {
    "sed": _handle_sed,
}

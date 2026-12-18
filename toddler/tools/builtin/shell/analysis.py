"""Shell command analysis backed by tree-sitter-bash.

The analyzer turns one shell command string into a :class:`ShellAnalysis`:
permission tier, whether the command mutates, the canonical resolved paths
it touches, and whether the analysis is complete enough to treat those
paths as exhaustive.  Parsing gives structure; a small command table
decides what each command touches.  Anything unmodeled or dynamic is
incomplete and falls back to the working directory as a guard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

import tree_sitter_bash
from tree_sitter import Language, Node, Parser, Tree

from toddler.tools.policy import Permission

__all__ = [
    "ShellAnalysis",
    "analyze_shell_command",
    "classify_command",
    "parse_shell",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LANGUAGE = Language(tree_sitter_bash.language())

_KNOWN_COMMANDS: set[str] = {
    # File reading
    "cat", "head", "tail", "less", "more",
    # Directory listing
    "ls", "dir", "tree",
    # Search
    "grep", "egrep", "fgrep", "find", "locate", "which", "whereis",
    # File info
    "file", "stat", "wc", "du", "df", "md5sum", "sha1sum", "sha256sum",
    # Process info
    "ps", "top", "htop", "pgrep", "pidof",
    # Network info
    "ifconfig", "ip", "netstat", "ss", "hostname", "ping",
    # Environment
    "env", "printenv", "pwd", "whoami", "id", "groups", "uname",
    "echo", "printf", "date", "uptime",
    # Git read-only
    "git",
    # Python/node read-only (running scripts is dangerous, but these are
    # commonly used to check versions / paths)
    "python", "python3", "node", "rustc", "go", "java",
    # Dev tool version checks
    "cargo", "make", "cmake", "gcc", "g++", "clang",
    # Text processing
    "awk", "sed", "cut", "sort", "uniq", "tr", "tee",
    "diff", "cmp", "comm",
    # Archival
    "tar", "gzip", "gunzip", "zip", "unzip",
}

_MUTATING_COMMANDS: set[str] = {
    "touch", "mkdir", "cp", "mv", "ln", "truncate",
}

_NO_FILE_COMMANDS: set[str] = {
    "echo", "printf", "pwd", "whoami", "id", "groups", "uname",
    "hostname", "date", "uptime", "ps", "top", "htop", "pgrep",
    "pidof", "ifconfig", "ip", "netstat", "ss", "ping", "true",
    "false", "basename", "dirname",
}

_GLOB_CHARS = "*?["
_GLOB_LIMIT = 200

_REDIRECT_NODE_TYPES = {"file_redirect", "heredoc_redirect"}

# Redirection operators whose destination is a file path.
_WRITE_REDIRECT_OPS = {">", ">>", ">|", "&>", "&>>", "<>"}
_READ_REDIRECT_OPS = {"<", "<>"}
_FD_REDIRECT_OPS = {"<&", ">&"}
_STRING_REDIRECT_OPS = {"<<<"}

_REDIRECT_OPERATORS = (
    _WRITE_REDIRECT_OPS
    | _READ_REDIRECT_OPS
    | _FD_REDIRECT_OPS
    | _STRING_REDIRECT_OPS
    | {"<<", "<<-"}
)

_GIT_MUTATING_SUBCOMMANDS = {
    "add", "am", "apply", "checkout", "cherry-pick", "clean", "clone",
    "commit", "merge", "mv", "pull", "push", "rebase", "reset",
    "restore", "revert", "rm", "stash", "switch", "tag",
}
_GIT_READ_SUBCOMMANDS = {
    "blame", "cat-file", "describe", "diff", "grep", "log", "ls-files",
    "ls-tree", "rev-list", "rev-parse", "show", "status",
}

_DYNAMIC_NODE_TYPES = {
    "simple_expansion",
    "expansion",
    "command_substitution",
    "arithmetic_expansion",
    "process_substitution",
    "brace_expression",
    "ansi_c_string",
}
_SUBSTITUTION_NODE_TYPES = {
    "command_substitution",
    "process_substitution",
    "arithmetic_expansion",
    "ansi_c_string",
}

_OPERATOR_TOKENS = {
    ";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}", "\n",
}

_SED_SCRIPT_MAX_BYTES = 64 * 1024
_SED_LONG_FLAGS = {
    "--quiet", "--silent", "--debug", "--posix", "--regexp-extended",
    "--separate", "--sandbox", "--unbuffered", "--null-data",
    "--zero-terminated", "--follow-symlinks", "--binary", "--help",
    "--version",
}
_SED_SHORT_FLAGS = set("nErsuzbaH")
_SED_SIMPLE_COMMANDS = frozenset("dDgGhHnNpPxzF=")


# ---------------------------------------------------------------------------
# Public result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ShellAnalysis:
    """What one shell command is understood to do.

    ``paths`` are the canonical resolved paths the command touches and
    are exhaustive only when ``complete`` is true; otherwise ``reason``
    names the first gap.  ``unresolved`` holds raw dynamic tokens that
    could not be resolved to concrete paths.  ``cwd`` is the resolved
    working directory, or the original value if it could not be resolved.
    """

    permission: Permission
    mutating: bool
    complete: bool
    paths: tuple[Path, ...]
    unresolved: tuple[str, ...] = ()
    cwd: Path | None = None
    reason: str | None = None


# ---------------------------------------------------------------------------
# Word parsing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Word:
    """One shell word after quote and escape decoding.

    ``text`` is the decoded value and ``raw`` its source spelling.
    ``dynamic`` marks runtime-dependent words (variables, brace
    expansion, substitutions); ``substitution`` marks command, process,
    arithmetic, and ANSI-C substitutions specifically.  ``glob`` records
    an unquoted glob, and ``quoted`` suppresses leading ``~`` expansion.
    """

    text: str
    raw: str
    dynamic: bool = False
    substitution: bool = False
    glob: bool = False
    quoted: bool = False


@dataclass
class _Effect:
    """What a command handler reports about one simple command.

    ``paths`` are words the command touches, resolved and recorded by
    the analyzer.  ``mutating``, ``complete``, and ``dangerous`` merge
    into the command's flags, with ``reason`` explaining an incomplete
    analysis.  ``mutating_known`` is currently unused.
    """

    paths: list[_Word] = field(default_factory=list)
    mutating: bool = False
    complete: bool = True
    reason: str | None = None
    mutating_known: bool = False
    dangerous: bool = False


def _text(node: Node) -> str:
    value = node.text
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace")


def _decode_unquoted(raw: str) -> str:
    """Remove shell backslash escapes from an unquoted word."""
    out: list[str] = []
    index = 0
    while index < len(raw):
        char = raw[index]
        if char == "\\" and index + 1 < len(raw):
            out.append(raw[index + 1])
            index += 2
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _decode_double_quoted(raw: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(raw):
        char = raw[index]
        if char == "\\" and index + 1 < len(raw):
            nxt = raw[index + 1]
            if nxt in '$`"\\\n':
                out.append(nxt)
                index += 2
                continue
        out.append(char)
        index += 1
    return "".join(out)


def _raw_has_glob(raw: str) -> bool:
    escaped = False
    for char in raw:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char in _GLOB_CHARS:
            return True
    return False


def _has_node_type(node: Node, types: set[str]) -> bool:
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in types:
            return True
        stack.extend(current.children)
    return False


def _word_from_node(node: Node) -> _Word:
    raw = _text(node)
    node_type = node.type

    if node_type == "command_name":
        parts = [
            _word_from_node(child)
            for child in node.children
            if child.type != "comment"
        ]
        if len(parts) == 1:
            return parts[0]
        return _combine_words(parts, raw)

    if node_type == "word":
        text = _decode_unquoted(raw)
        if _has_brace_expansion(text):
            return _Word(
                text=raw, raw=raw, dynamic=True,
                substitution=False, quoted=False,
            )
        return _Word(
            text=text,
            raw=raw,
            glob=_raw_has_glob(raw),
        )

    if node_type == "raw_string":
        inner = raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] == "'" else raw
        return _Word(text=inner, raw=raw, quoted=True)

    if node_type == "string":
        if _has_node_type(node, _DYNAMIC_NODE_TYPES):
            return _dynamic_word(node, raw)
        inner = raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] == '"' else raw
        return _Word(
            text=_decode_double_quoted(inner),
            raw=raw,
            quoted=True,
        )

    if node_type in _DYNAMIC_NODE_TYPES or node_type in {
        "simple_expansion", "expansion",
    }:
        return _dynamic_word(node, raw)

    if node_type == "concatenation":
        parts = [_word_from_node(child) for child in node.children]
        return _combine_words(parts, raw)

    if node_type in {"number", "integer", "file_descriptor"}:
        return _Word(text=raw, raw=raw, quoted=True)

    if _has_node_type(node, _DYNAMIC_NODE_TYPES):
        return _dynamic_word(node, raw)
    return _Word(text=raw, raw=raw, quoted=True)


def _dynamic_word(node: Node, raw: str) -> _Word:
    return _Word(
        text=raw,
        raw=raw,
        dynamic=True,
        substitution=_has_node_type(node, _SUBSTITUTION_NODE_TYPES),
    )


def _combine_words(parts: list[_Word], raw: str) -> _Word:
    if not parts:
        return _Word(text="", raw=raw, quoted=True)
    if any(part.dynamic for part in parts):
        return _Word(
            text=raw,
            raw=raw,
            dynamic=True,
            substitution=any(part.substitution for part in parts),
        )
    text = "".join(part.text for part in parts)
    return _Word(
        text=text,
        raw=raw,
        glob=any(part.glob for part in parts),
        quoted=all(part.quoted for part in parts),
    )


def _has_brace_expansion(text: str) -> bool:
    """Whether an unquoted word looks like shell brace expansion."""
    start = text.find("{")
    while start != -1:
        end = text.find("}", start + 1)
        if end != -1:
            inner = text[start + 1:end]
            if "," in inner or ".." in inner:
                return True
        start = text.find("{", start + 1)
    return False


def _literal_word(value: str) -> _Word:
    return _Word(
        text=value,
        raw=value,
        glob=any(char in value for char in _GLOB_CHARS),
    )


def _sed_literal_word(value: str) -> _Word:
    """A filename written inside a sed script (no shell expansion)."""
    return _Word(text=value, raw=value, quoted=True)


def _glob_matches(path: Path) -> list[Path]:
    try:
        return list(islice(path.parent.glob(path.name), _GLOB_LIMIT))
    except (OSError, ValueError):
        return []


# ---------------------------------------------------------------------------
# Permission helpers
# ---------------------------------------------------------------------------


def _is_mutating_git_command(args: list[str]) -> bool:
    """Whether git arguments include a mutating subcommand."""
    words = [arg for arg in args if not arg.startswith("-")]
    if any(word in _GIT_MUTATING_SUBCOMMANDS for word in words):
        return True
    if "branch" in words:
        try:
            branch_index = args.index("branch")
        except ValueError:
            branch_index = -1
        rest = args[branch_index + 1:] if branch_index >= 0 else []
        if any(
            arg in {
                "-d", "-D", "--delete", "-m", "-M", "--move",
                "-c", "-C", "--copy",
            }
            for arg in rest
        ):
            return True
        if any(not arg.startswith("-") for arg in rest):
            return True
    return False


def _is_executing_script(args: list[str]) -> bool:
    """Whether a python/node invocation runs code."""
    for token in args:
        if token.startswith("-") and token not in ("-c", "-m"):
            continue
        return True
    return False


def _segment_is_dangerous(
    base: str,
    args: list[_Word],
    *,
    has_assignment: bool,
    has_substitution: bool,
) -> bool:
    if has_assignment or has_substitution or not base:
        return True
    if base not in _KNOWN_COMMANDS and base not in _MUTATING_COMMANDS:
        return True
    texts = [word.raw if word.dynamic else word.text for word in args]
    if base == "git":
        if any(word.dynamic for word in args):
            return True
        return _is_mutating_git_command(texts)
    if base in ("python", "python3", "node"):
        return _is_executing_script(texts)
    if base == "find":
        return any(
            not word.dynamic
            and word.text in {
                "-delete", "-exec", "-execdir", "-ok", "-okdir",
                "-fprint", "-fprint0", "-fprintf", "-fls",
            }
            for word in args
        )
    if base == "cargo":
        return any(text == "install" for text in texts)
    return False


# ---------------------------------------------------------------------------
# Option parsing helpers
# ---------------------------------------------------------------------------


def _parse_options(
    args: list[_Word],
    *,
    short_flags: set[str] = frozenset(),
    long_flags: set[str] = frozenset(),
    short_values: set[str] = frozenset(),
    long_values: set[str] = frozenset(),
) -> tuple[list[_Word], list[tuple[str, _Word]], bool]:
    """Split args into operands, option values, and an unknown-flag flag."""
    operands: list[_Word] = []
    values: list[tuple[str, _Word]] = []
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
                    values.append((name, _literal_word(value)))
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
                        (f"-{char}", _literal_word(cluster[position + 1:])),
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


def _operands_without_stdin(operands: list[_Word]) -> list[_Word]:
    return [
        word for word in operands
        if not (not word.dynamic and word.text == "-")
    ]


def _looks_like_path(word: _Word, cwd: Path | None) -> bool:
    if word.dynamic:
        return True
    text = word.text
    if not text or text == "-" or text.startswith("-"):
        return False
    if any(char in text for char in "/*?[~"):
        return True
    if text in (".", ".."):
        return True
    if cwd is not None:
        try:
            if (cwd / text).exists() or (cwd / text).is_symlink():
                return True
        except OSError:
            pass
    return False


# ---------------------------------------------------------------------------
# Sed script scanning
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Analyzer
# ---------------------------------------------------------------------------


class _Analyzer:
    def __init__(self, command: str, cwd: Path) -> None:
        self._command = command
        self._raw_cwd = cwd
        self._cwd: Path | None = self._resolve_cwd(cwd)
        self._paths: set[Path] = set()
        self._unresolved: list[str] = []
        self._mutating = False
        self._complete = True
        self._reason: str | None = None
        self._dangerous = False
        self._saw_command = False

    @staticmethod
    def _resolve_cwd(cwd: Path) -> Path | None:
        try:
            expanded = cwd.expanduser()
        except (RuntimeError, ValueError):
            return None
        if not expanded.is_absolute():
            return None
        try:
            return expanded.resolve()
        except (OSError, RuntimeError, ValueError):
            return None

    def _mark_incomplete(self, reason: str) -> None:
        self._complete = False
        if self._reason is None:
            self._reason = reason

    def _mark_dangerous(self) -> None:
        self._dangerous = True

    def run(self, tree: Tree) -> ShellAnalysis:
        root = tree.root_node
        if root.has_error:
            self._mark_incomplete("parse error")
            self._mark_dangerous()
            self._mutating = True
        elif not self._command.strip():
            self._mark_incomplete("empty command")
            self._mark_dangerous()
            self._mutating = True
        else:
            if self._cwd is None:
                self._mark_incomplete("invalid working directory")
            self._analyze_node(root)
        if not self._saw_command:
            self._mark_dangerous()
            if not root.has_error and self._command.strip():
                self._mark_incomplete("no command")
        if self._dangerous:
            permission = Permission.SHELL_DANGEROUS
        elif self._mutating:
            permission = Permission.SHELL_MUTATING
        else:
            permission = Permission.SHELL_SAFE
        cwd_value = self._cwd if self._cwd is not None else self._raw_cwd
        return ShellAnalysis(
            permission=permission,
            mutating=self._mutating,
            complete=self._complete,
            paths=tuple(sorted(self._paths, key=str)),
            unresolved=tuple(dict.fromkeys(self._unresolved)),
            cwd=cwd_value,
            reason=self._reason,
        )

    # ------------------------------------------------------------------
    # AST walking
    # ------------------------------------------------------------------

    def _analyze_node(self, node: Node) -> None:
        node_type = node.type
        if node_type in {"comment"}:
            return
        if node_type == "program":
            self._analyze_sequence(node)
            return
        if node_type == "list":
            self._analyze_sequence(node)
            return
        if node_type == "pipeline":
            self._analyze_sequence(node)
            return
        if node_type == "redirected_statement":
            self._analyze_redirected_statement(node)
            return
        if node_type == "command":
            self._analyze_command(node)
            return
        if node_type in _REDIRECT_NODE_TYPES:
            self._apply_redirect(node)
            return
        if node_type == "variable_assignment":
            self._mark_incomplete("variable assignment")
            self._mark_dangerous()
            return
        self._analyze_unsupported(node)

    def _analyze_sequence(self, node: Node) -> None:
        for child in node.children:
            child_type = child.type
            if child_type == "comment":
                continue
            if child_type == "&":
                self._mark_incomplete("background command")
                continue
            if child_type in _OPERATOR_TOKENS:
                continue
            if child_type in _REDIRECT_NODE_TYPES:
                self._apply_redirect(child)
                continue
            self._analyze_node(child)

    def _analyze_redirected_statement(self, node: Node) -> None:
        body = node.child_by_field_name("body")
        for child in node.children:
            if child.type in _REDIRECT_NODE_TYPES:
                self._apply_redirect(child)
        if body is not None:
            self._analyze_node(body)
        else:
            self._walk_commands(node)

    def _analyze_unsupported(self, node: Node) -> None:
        self._mark_incomplete(f"unsupported syntax: {node.type}")
        self._mark_dangerous()
        self._mutating = True
        self._walk_commands(node)

    def _walk_commands(self, node: Node) -> None:
        for child in node.children:
            child_type = child.type
            if child_type == "comment":
                continue
            if child_type in {
                "command", "redirected_statement", "pipeline", "list",
                "program",
            }:
                self._analyze_node(child)
            elif child_type in _REDIRECT_NODE_TYPES:
                self._apply_redirect(child)
            elif child.children:
                self._walk_commands(child)

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def _analyze_command(self, node: Node) -> None:  # noqa: C901
        self._saw_command = True
        name_node = node.child_by_field_name("name")
        if name_node is None:
            name_node = next(
                (child for child in node.children
                 if child.type == "command_name"),
                None,
            )
        assignments = [
            child for child in node.children
            if child.type == "variable_assignment"
        ]
        if assignments:
            self._mark_incomplete("variable assignment")
            self._mark_dangerous()

        argument_nodes: list[Node] = []
        for index, child in enumerate(node.children):
            field = node.field_name_for_child(index)
            if child.type in _REDIRECT_NODE_TYPES:
                self._apply_redirect(child)
            elif field == "argument":
                argument_nodes.append(child)
            elif (
                child is name_node
                or child.type in {"command_name", "variable_assignment"}
                or child.type == "comment"
            ):
                continue
            elif child.is_named:
                argument_nodes.append(child)

        if name_node is None:
            self._mark_incomplete("missing command name")
            self._mark_dangerous()
            return

        command_word = _word_from_node(name_node)
        if command_word.dynamic:
            self._mark_incomplete("dynamic command name")
            self._mark_dangerous()
            self._mutating = True
            self._unresolved.append(command_word.raw)
            return
        command_text = command_word.text
        base = command_text.rsplit("/", 1)[-1]

        words = [_word_from_node(child) for child in argument_nodes]
        has_substitution = any(word.substitution for word in words)
        if has_substitution:
            self._mark_dangerous()
            self._mark_incomplete("command substitution")
            self._mutating = True
        if any(word.dynamic for word in words):
            self._mark_incomplete("dynamic argument")
            for word in words:
                if word.dynamic:
                    self._unresolved.append(word.raw)

        if _segment_is_dangerous(
            base,
            words,
            has_assignment=bool(assignments),
            has_substitution=has_substitution,
        ):
            self._mark_dangerous()

        effect = self._effect_for(base, words)
        if effect.dangerous:
            self._mark_dangerous()
        if effect.mutating:
            self._mutating = True
        if not effect.complete:
            self._mark_incomplete(effect.reason or f"unsupported {base}")
        for word in effect.paths:
            self._record_word(word)

    def _effect_for(self, base: str, words: list[_Word]) -> _Effect:
        if base in ("python", "python3", "node"):
            return self._handle_interpreter(words)
        if base == "git":
            return self._handle_git(words)
        if base == "cat":
            return self._handle_read_simple(
                words,
                short_flags=set("AbEEnstTuv"),
                long_flags={
                    "--show-all", "--number-nonblank", "--show-ends",
                    "--number", "--squeeze-blank", "--show-tabs",
                    "--show-nonprinting",
                },
            )
        if base in ("head", "tail"):
            return self._handle_read_simple(
                words,
                short_flags=set("qvfF"),
                long_flags={
                    "--quiet", "--silent", "--verbose", "--follow",
                    "--retry", "--zero-terminated", "--null",
                },
                short_values={"n", "c"},
                long_values={"--lines", "--bytes"},
            )
        if base == "wc":
            return self._handle_read_simple(
                words,
                short_flags=set("cmlLw"),
                long_flags={
                    "--bytes", "--chars", "--lines", "--max-line-length",
                    "--words",
                },
                long_values={"--files0-from"},
                path_value_options={"--files0-from"},
            )
        if base == "ls":
            return self._handle_ls(words)
        if base in ("grep", "egrep", "fgrep"):
            return self._handle_grep(words)
        if base == "find":
            return self._handle_find(words)
        if base in ("rm", "rmdir", "mkdir", "touch", "tee", "truncate"):
            return self._handle_write_simple(base, words)
        if base in ("cp", "mv", "ln"):
            return self._handle_transfer(base, words)
        if base in ("sed", "awk"):
            return self._handle_text_tool(base, words)
        if base in _NO_FILE_COMMANDS:
            return _Effect(mutating=False)
        return self._generic_effect(base, words)

    # ------------------------------------------------------------------
    # Read-only commands
    # ------------------------------------------------------------------

    def _handle_read_simple(
        self,
        words: list[_Word],
        *,
        short_flags: set[str] = frozenset(),
        long_flags: set[str] = frozenset(),
        short_values: set[str] = frozenset(),
        long_values: set[str] = frozenset(),
        path_value_options: set[str] = frozenset(),
    ) -> _Effect:
        operands, values, unknown = _parse_options(
            words,
            short_flags=short_flags,
            long_flags=long_flags,
            short_values=short_values,
            long_values=long_values,
        )
        effect = _Effect(complete=not unknown)
        if unknown:
            effect.reason = "unknown option"
        for name, word in values:
            if name in path_value_options:
                effect.paths.append(word)
        effect.paths.extend(_operands_without_stdin(operands))
        return effect

    def _handle_ls(self, words: list[_Word]) -> _Effect:
        effect = self._handle_read_simple(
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
        if effect.complete and not effect.paths:
            effect.paths.append(_Word(text=".", raw=".", quoted=True))
        return effect

    def _handle_grep(self, words: list[_Word]) -> _Effect:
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
        operands, values, unknown = _parse_options(
            words,
            short_flags=short_flags,
            long_flags=long_flags,
            short_values=short_values,
            long_values=long_values,
        )
        effect = _Effect(complete=not unknown)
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
                effect.paths.append(value)
        if not pattern_supplied and operands:
            operands = operands[1:]
        operands = _operands_without_stdin(operands)
        effect.paths.extend(operands)
        if recursive and not operands:
            effect.paths.append(_Word(text=".", raw=".", quoted=True))
        return effect

    def _handle_find(self, words: list[_Word]) -> _Effect:
        effect = _Effect()
        index = 0
        roots: list[_Word] = []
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
            roots = [_Word(text=".", raw=".", quoted=True)]
        effect.paths.extend(roots)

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
        return effect

    # ------------------------------------------------------------------
    # Mutating commands
    # ------------------------------------------------------------------

    def _handle_write_simple(
        self, base: str, words: list[_Word],
    ) -> _Effect:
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

        operands, values, unknown = _parse_options(
            words,
            short_flags=short_flags,
            long_flags=long_flags,
            short_values=short_values,
            long_values=long_values,
        )
        effect = _Effect(
            mutating=True,
            mutating_known=True,
            complete=not unknown,
        )
        if unknown:
            effect.reason = "unknown option"
        for name, word in values:
            if name in path_values:
                effect.paths.append(word)
        operands = _operands_without_stdin(operands)
        if not operands:
            effect.complete = False
            effect.reason = "missing target operand"
        effect.paths.extend(operands)
        if base == "tee" and not operands:
            effect.mutating = False
            effect.mutating_known = True
        return effect

    def _handle_transfer(self, base: str, words: list[_Word]) -> _Effect:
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
        operands, values, unknown = _parse_options(
            words,
            short_flags=short_flags,
            long_flags=long_flags,
            short_values={"t", "S"},
            long_values={"--target-directory", "--suffix"},
        )
        effect = _Effect(
            mutating=True,
            mutating_known=True,
            complete=not unknown,
        )
        if unknown:
            effect.reason = "unknown option"
        target_directory: _Word | None = None
        for name, value in values:
            if name in ("-t", "--target-directory"):
                target_directory = value
        operands = _operands_without_stdin(operands)
        if target_directory is not None:
            effect.paths.append(target_directory)
            effect.paths.extend(operands)
            if not operands:
                effect.complete = False
                effect.reason = "missing source operand"
        else:
            if len(operands) < 2:
                effect.complete = False
                effect.reason = "missing destination operand"
            effect.paths.extend(operands)
        return effect

    def _handle_text_tool(self, base: str, words: list[_Word]) -> _Effect:
        if base == "sed":
            return self._handle_sed(words)
        return self._handle_awk(words)

    def _handle_sed(self, words: list[_Word]) -> _Effect:  # noqa: C901
        effect = _Effect()
        inline_scripts: list[_Word] = []
        script_files: list[_Word] = []
        positionals: list[_Word] = []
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
                        inline_scripts.append(_literal_word(value))
                    elif index < len(words):
                        inline_scripts.append(words[index])
                        index += 1
                    else:
                        unknown = True
                elif name == "--file":
                    saw_script_flag = True
                    if separator:
                        script_files.append(_literal_word(value))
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
                        suffix, index = self._bsd_in_place_suffix(
                            words, index, saw_script_flag,
                        )
                    position = len(cluster)
                    break
                if char in ("e", "f"):
                    saw_script_flag = True
                    remainder = cluster[position + 1:]
                    value_word: _Word | None = None
                    if remainder:
                        value_word = _literal_word(remainder)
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
        operands = _operands_without_stdin(positionals)

        if unknown:
            self._sed_incomplete(effect, "unknown option")
        if not inline_scripts and not script_files and not no_script_needed:
            self._sed_incomplete(effect, "missing sed script")

        for script in inline_scripts:
            if script.dynamic:
                effect.paths.append(script)
                self._sed_incomplete(
                    effect, "dynamic sed script", dangerous=True,
                )
                continue
            if script.glob:
                self._sed_incomplete(
                    effect, "glob sed script", dangerous=True,
                )
                continue
            self._apply_sed_report(effect, _scan_sed_script(script.text))

        for script_file in script_files:
            effect.paths.append(script_file)
            if script_file.dynamic:
                self._sed_incomplete(
                    effect, "dynamic sed script file", dangerous=True,
                )
                continue
            if script_file.glob:
                self._sed_incomplete(
                    effect, "glob sed script file", dangerous=True,
                )
                continue
            path = self._absolute_path(
                script_file.text, expand_tilde=not script_file.quoted,
            )
            if path is None:
                self._sed_incomplete(
                    effect, "unresolved sed script file", dangerous=True,
                )
                continue
            source = self._read_sed_script(path)
            if source is None:
                self._sed_incomplete(
                    effect, "unreadable sed script file", dangerous=True,
                )
                continue
            self._apply_sed_report(effect, _scan_sed_script(source))

        effect.paths.extend(operands)
        if in_place:
            effect.mutating = True
            if not operands:
                self._sed_incomplete(effect, "missing sed input file")
            elif suffix:
                if "/" in suffix or "*" in suffix:
                    self._sed_incomplete(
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
                        effect.paths.append(
                            _Word(
                                text=operand.text + suffix,
                                raw=operand.raw + suffix,
                                quoted=operand.quoted,
                            )
                        )
        return effect

    @staticmethod
    def _bsd_in_place_suffix(
        words: list[_Word],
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

    @staticmethod
    def _sed_incomplete(
        effect: _Effect,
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
        self, effect: _Effect, report: _SedScriptReport,
    ) -> None:
        for name in report.read_files:
            effect.paths.append(_sed_literal_word(name))
        for name in report.write_files:
            effect.paths.append(_sed_literal_word(name))
            effect.mutating = True
        if not report.complete:
            self._sed_incomplete(
                effect, report.reason or "sed script", dangerous=True,
            )

    @staticmethod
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

    def _handle_awk(self, words: list[_Word]) -> _Effect:  # noqa: C901
        effect = _Effect(mutating=True, complete=False, reason="awk program")
        program_seen = False
        script_file_seen = False
        index = 0
        while index < len(words):
            word = words[index]
            if word.dynamic:
                effect.paths.append(word)
                index += 1
                continue
            text = word.text
            if text == "-" or not text.startswith("-"):
                if not program_seen and not script_file_seen:
                    program_seen = True
                else:
                    effect.paths.append(word)
                index += 1
                continue
            if text.startswith("--"):
                name, separator, value = text.partition("=")
                if name == "--file":
                    script_file_seen = True
                    if separator:
                        effect.paths.append(_literal_word(value))
                    elif index + 1 < len(words):
                        index += 1
                        effect.paths.append(words[index])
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
                    effect.paths.append(_literal_word(remainder))
                elif index + 1 < len(words):
                    index += 1
                    effect.paths.append(words[index])
            index += 1
        return effect

    def _handle_interpreter(self, words: list[_Word]) -> _Effect:
        args = [word.raw if word.dynamic else word.text for word in words]
        if not _is_executing_script(args):
            return _Effect(mutating=False, complete=True)
        effect = _Effect(mutating=True, mutating_known=True, complete=False)
        effect.reason = "interpreter execution"
        for word in words:
            if word.dynamic or _looks_like_path(word, self._cwd):
                effect.paths.append(word)
        return effect

    def _handle_git(self, words: list[_Word]) -> _Effect:
        effect = _Effect()
        base = self._cwd
        git_dirs: list[Path] = []
        work_trees: list[Path] = []
        index = 0
        while index < len(words):
            word = words[index]
            if word.dynamic:
                effect.complete = False
                effect.reason = "dynamic git option"
                effect.mutating = True
                effect.mutating_known = True
                index += 1
                continue
            text = word.text
            if text == "-C":
                if index + 1 >= len(words) or words[index + 1].dynamic:
                    effect.complete = False
                    effect.reason = "dynamic git -C"
                    index += 2
                    continue
                candidate = self._resolve_text(
                    words[index + 1].text, base=base,
                )
                if candidate is None:
                    effect.complete = False
                    effect.reason = "unresolvable git -C"
                else:
                    base = candidate
                index += 2
                continue
            if text == "-c":
                index += 2
                continue
            if text == "--no-pager" or text in {
                "--bare", "--paginate", "-p", "--no-replace-objects",
                "--literal-pathspecs", "--glob-pathspecs",
                "--noglob-pathspecs", "--icase-pathspecs",
                "--no-optional-locks", "--version", "--help",
            }:
                index += 1
                continue
            if text.startswith("--git-dir="):
                path = self._resolve_text(text.split("=", 1)[1], base=base)
                if path is None:
                    effect.complete = False
                    effect.reason = "unresolvable git dir"
                else:
                    git_dirs.append(path)
                index += 1
                continue
            if text == "--git-dir":
                if index + 1 < len(words) and not words[index + 1].dynamic:
                    path = self._resolve_text(
                        words[index + 1].text, base=base,
                    )
                    if path is None:
                        effect.complete = False
                    else:
                        git_dirs.append(path)
                    index += 2
                    continue
                effect.complete = False
                index += 1
                continue
            if text.startswith("--work-tree="):
                path = self._resolve_text(text.split("=", 1)[1], base=base)
                if path is None:
                    effect.complete = False
                    effect.reason = "unresolvable work tree"
                else:
                    work_trees.append(path)
                index += 1
                continue
            if text == "--work-tree":
                if index + 1 < len(words) and not words[index + 1].dynamic:
                    path = self._resolve_text(
                        words[index + 1].text, base=base,
                    )
                    if path is None:
                        effect.complete = False
                    else:
                        work_trees.append(path)
                    index += 2
                    continue
                effect.complete = False
                index += 1
                continue
            if text.startswith("-"):
                effect.complete = False
                effect.reason = f"unknown git option {text}"
                index += 1
                continue
            break

        if index >= len(words):
            subcommand = ""
            rest: list[_Word] = []
        else:
            subcommand_word = words[index]
            subcommand = subcommand_word.text
            rest = words[index + 1:]

        if base is None:
            effect.complete = False
            effect.reason = "unresolvable git cwd"
        else:
            scope_paths = [base, *git_dirs, *work_trees]
            for path in scope_paths:
                effect.paths.append(
                    _Word(text=str(path), raw=str(path), quoted=True),
                )

        if not subcommand:
            if self._cwd is None:
                effect.complete = False
            return effect

        rest_texts = [word.raw if word.dynamic else word.text for word in rest]
        args = [subcommand, *rest_texts]
        if _is_mutating_git_command(args):
            effect.mutating = True
            effect.mutating_known = True
        if subcommand in _GIT_MUTATING_SUBCOMMANDS:
            effect.mutating = True
            effect.mutating_known = True
        if subcommand == "clone":
            effect.complete = False
            effect.reason = "git clone target unknown"
            effect.mutating = True
            effect.mutating_known = True
        elif subcommand in _GIT_MUTATING_SUBCOMMANDS:
            pass
        elif subcommand in _GIT_READ_SUBCOMMANDS:
            effect.mutating = False
            effect.mutating_known = True
        elif subcommand in ("branch",):
            effect.mutating_known = True
        elif subcommand in ("config", "remote", "submodule", "worktree"):
            effect.complete = False
            effect.reason = f"unmodeled git {subcommand}"
            effect.mutating = True
            effect.mutating_known = True
        else:
            effect.complete = False
            effect.reason = f"unsupported git subcommand {subcommand}"
            effect.mutating = True
            effect.mutating_known = True
        return effect

    def _resolve_text(
        self, text: str, *, base: Path | None,
    ) -> Path | None:
        try:
            path = Path(text)
            if not path.is_absolute():
                if base is None:
                    return None
                path = base / path
            return path.resolve()
        except (OSError, RuntimeError, ValueError):
            return None

    # ------------------------------------------------------------------
    # Generic fallback and path recording
    # ------------------------------------------------------------------

    def _generic_effect(self, base: str, words: list[_Word]) -> _Effect:
        effect = _Effect(complete=False, reason=f"unsupported {base}")
        effect.mutating = True
        effect.mutating_known = True
        operands, _values, _unknown = _parse_options(words)
        if base in {"grep", "egrep", "fgrep", "sed", "awk"}:
            operands = operands[1:]
        for word in operands:
            if word.dynamic or _looks_like_path(word, self._cwd):
                effect.paths.append(word)
        return effect

    def _record_word(self, word: _Word) -> None:
        if word.dynamic:
            self._mark_incomplete("dynamic path")
            self._unresolved.append(word.raw)
            return
        if word.glob:
            self._mark_incomplete("glob")
            path = self._absolute_path(word.text, expand_tilde=True)
            if path is None:
                self._unresolved.append(word.raw)
                return
            for match in _glob_matches(path):
                self._add_resolved(match)
            return
        path = self._absolute_path(
            word.text, expand_tilde=not word.quoted,
        )
        if path is None:
            self._mark_incomplete("unresolvable path")
            self._unresolved.append(word.raw)
            return
        self._paths.add(path)

    def _absolute_path(
        self, text: str, *, expand_tilde: bool,
    ) -> Path | None:
        if not text or text == "-":
            return None
        try:
            path = Path(text)
            if expand_tilde and not path.is_absolute():
                path = path.expanduser()
            if not path.is_absolute():
                if self._cwd is None:
                    return None
                path = self._cwd / path
            return path.resolve()
        except (OSError, RuntimeError, ValueError):
            return None

    def _add_resolved(self, path: Path) -> None:
        try:
            self._paths.add(path.resolve())
        except (OSError, RuntimeError, ValueError):
            self._unresolved.append(str(path))

    def _apply_redirect(self, node: Node) -> None:
        if node.type == "heredoc_redirect":
            self._mark_incomplete("heredoc")
            return
        destination = node.child_by_field_name("destination")
        if destination is None:
            self._mark_incomplete("redirection")
            return
        operator = ""
        for child in node.children:
            if child.id == destination.id:
                continue
            child_text = _text(child)
            if child_text in _REDIRECT_OPERATORS:
                operator = child_text
                break
        if not operator:
            self._mark_incomplete("redirection")
            return
        if operator in _STRING_REDIRECT_OPS:
            return
        if operator in _FD_REDIRECT_OPS:
            if destination.type in {"number", "file_descriptor"}:
                return
            if _text(destination) == "-":
                return
        word = _word_from_node(destination)
        if word.substitution:
            self._mark_dangerous()
            self._mark_incomplete("redirect substitution")
        if operator in _WRITE_REDIRECT_OPS:
            self._mutating = True
            self._record_word(word)
        elif operator in _READ_REDIRECT_OPS:
            self._record_word(word)
        else:
            self._mark_incomplete("redirection")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def parse_shell(command: str) -> Tree:
    """Parse *command* with the tree-sitter bash grammar."""
    return Parser(_LANGUAGE).parse(command.encode("utf-8"))


def analyze_shell_command(command: str, cwd: Path) -> ShellAnalysis:
    """Analyze *command* as it would run with working directory *cwd*."""
    tree = parse_shell(command)
    return _Analyzer(command, cwd).run(tree)


def classify_command(command: str) -> Permission:
    """Classify a shell command as safe or dangerous.

    Rules:
    1. Malformed/empty commands and unsupported constructs are dangerous.
    2. Command substitutions and unparseable syntax are dangerous.
    3. Every simple command must be in the known-safe set, with git and
       interpreter segments checked for mutating/executing forms.
    4. Unknown commands or options default to dangerous.
    """
    return analyze_shell_command(command, Path.cwd()).permission

"""AST walker that turns a parsed shell command into a ShellAnalysis."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_bash
from tree_sitter import Language, Node, Parser, Tree

from toddler.tools.builtin.shell.analysis.handlers import (
    HandlerContext,
    effect_for,
)
from toddler.tools.builtin.shell.analysis.models import ShellAnalysis, Word
from toddler.tools.builtin.shell.analysis.paths import (
    absolute_path,
    glob_matches,
    resolve_cwd,
)
from toddler.tools.builtin.shell.analysis.rules import segment_is_dangerous
from toddler.tools.builtin.shell.analysis.words import (
    node_text,
    word_from_node,
)
from toddler.tools.policy import Permission

__all__ = [
    "analyze_shell_command",
    "classify_command",
    "parse_shell",
]

_LANGUAGE = Language(tree_sitter_bash.language())

_REDIRECT_NODE_TYPES = {
    "file_redirect", "heredoc_redirect", "herestring_redirect",
}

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

# Commands that detach a process from the foreground shell.  Their whole
# point is to outlive the call or move the process out of reach, which the
# tool's timeout and process-group cleanup cannot cover.
_FORBIDDEN_COMMANDS = {"bg", "coproc", "disown", "nohup", "setsid"}

# Named node kinds the walker passes through: containers, words and
# expansions, and heredoc pieces.  Any other named node that is not
# handled specially is unsupported syntax — conservative, so a construct
# the analyzer has not modeled still marks the command dangerous.
_TRANSPARENT_NODE_TYPES = frozenset({
    # Statement containers
    "program", "list", "pipeline", "redirected_statement", "comment",
    # Words, expansions, and expressions
    "command_name", "word", "number", "string", "string_content",
    "raw_string", "ansi_c_string", "translated_string", "concatenation",
    "simple_expansion", "expansion", "brace_expression",
    "arithmetic_expansion", "command_substitution", "process_substitution",
    "regex", "extglob_pattern", "array", "subscript", "variable_name",
    "special_variable_name", "file_descriptor", "test_operator",
    "unary_expression", "binary_expression", "postfix_expression",
    "parenthesized_expression", "ternary_expression",
    # Heredoc pieces
    "heredoc_start", "heredoc_body", "heredoc_content", "heredoc_end",
})


class _Analyzer:
    def __init__(self, command: str, cwd: Path) -> None:
        self._command = command
        self._raw_cwd = cwd
        self._cwd: Path | None = resolve_cwd(cwd)
        self._paths: set[Path] = set()
        self._unresolved: list[str] = []
        self._mutating = False
        self._complete = True
        self._reason: str | None = None
        self._forbidden: str | None = None
        self._dangerous = False
        self._saw_command = False

    def _mark_incomplete(self, reason: str) -> None:
        self._complete = False
        if self._reason is None:
            self._reason = reason

    def _mark_forbidden(self, reason: str) -> None:
        if self._forbidden is None:
            self._forbidden = reason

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
            self._walk(root)
        if not self._saw_command:
            self._mark_dangerous()
            if not root.has_error and self._command.strip():
                self._mark_incomplete("no command")
        if self._forbidden is not None:
            permission = Permission.SHELL_FORBIDDEN
        elif self._dangerous:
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
            forbidden=self._forbidden,
        )

    # ------------------------------------------------------------------
    # AST walking
    # ------------------------------------------------------------------

    def _walk(self, node: Node) -> None:  # noqa: C901
        """Recursively visit every node, handling the ones that carry meaning.

        ``command`` nodes and redirect nodes are the only places effects,
        paths, and command-level permission come from; ``&`` tokens and
        ``variable_assignment`` nodes contribute flags; every other named
        node is either transparent (containers, words, expansions) or
        unsupported syntax, which marks the command conservative and is
        still traversed so commands nested inside it are analyzed.
        """
        node_type = node.type
        if node_type == "&":
            self._mark_incomplete("background command")
            self._mark_forbidden("background execution (&)")
        elif node_type == "command":
            self._analyze_command(node)
        elif node_type in _REDIRECT_NODE_TYPES:
            self._apply_redirect(node)
        elif node_type == "variable_assignment":
            self._mark_incomplete("variable assignment")
            self._mark_dangerous()
        elif node.is_named and node_type not in _TRANSPARENT_NODE_TYPES:
            self._mark_incomplete(f"unsupported syntax: {node_type}")
            self._mark_dangerous()
            self._mutating = True
        for child in node.children:
            self._walk(child)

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
                continue
            if field == "argument":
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

        command_word = word_from_node(name_node)
        if command_word.dynamic:
            self._mark_incomplete("dynamic command name")
            self._mark_dangerous()
            self._mutating = True
            self._unresolved.append(command_word.raw)
            return
        command_text = command_word.text
        base = command_text.rsplit("/", 1)[-1]
        if base in _FORBIDDEN_COMMANDS:
            self._mark_forbidden(f"background command '{base}'")

        words = [word_from_node(child) for child in argument_nodes]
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

        if segment_is_dangerous(
            base,
            words,
            has_assignment=bool(assignments),
            has_substitution=has_substitution,
        ):
            self._mark_dangerous()

        effect = effect_for(base, words, HandlerContext(self._cwd))
        if effect.dangerous:
            self._mark_dangerous()
        if effect.mutating:
            self._mutating = True
        if not effect.complete:
            self._mark_incomplete(effect.reason or f"unsupported {base}")
        for word in effect.paths:
            self._record_word(word)

    # ------------------------------------------------------------------
    # Path recording and redirections
    # ------------------------------------------------------------------

    def _record_word(self, word: Word) -> None:
        if word.dynamic:
            self._mark_incomplete("dynamic path")
            self._unresolved.append(word.raw)
            return
        if word.glob:
            self._mark_incomplete("glob")
            path = absolute_path(
                word.text, cwd=self._cwd, expand_tilde=True,
            )
            if path is None:
                self._unresolved.append(word.raw)
                return
            for match in glob_matches(path):
                self._add_resolved(match)
            return
        path = absolute_path(
            word.text, cwd=self._cwd, expand_tilde=not word.quoted,
        )
        if path is None:
            self._mark_incomplete("unresolvable path")
            self._unresolved.append(word.raw)
            return
        self._paths.add(path)

    def _add_resolved(self, path: Path) -> None:
        try:
            self._paths.add(path.resolve())
        except (OSError, RuntimeError, ValueError):
            self._unresolved.append(str(path))

    def _apply_redirect(self, node: Node) -> None:  # noqa: C901
        if node.type == "heredoc_redirect":
            self._mark_incomplete("heredoc")
            return
        if node.type == "herestring_redirect":
            destination = next(
                (child for child in node.children if child.is_named), None,
            )
            if destination is not None:
                word = word_from_node(destination)
                if word.substitution:
                    self._mark_dangerous()
                    self._mark_incomplete("redirect substitution")
            return
        destination = node.child_by_field_name("destination")
        if destination is None:
            self._mark_incomplete("redirection")
            return
        operator = ""
        for child in node.children:
            if child.id == destination.id:
                continue
            child_text = node_text(child)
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
            if node_text(destination) == "-":
                return
        word = word_from_node(destination)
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

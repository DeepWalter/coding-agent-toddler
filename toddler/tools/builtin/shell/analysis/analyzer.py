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
from toddler.tools.policy import ActionType, Permission, RiskLevel
from toddler.tools.reach import PathReach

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

# Substitution nodes run their body in a child shell: assignments inside
# bind in that scope but must not escape to the parent.
_ISOLATED_SCOPE_TYPES = frozenset({
    "command_substitution", "process_substitution",
})


class _Analyzer:
    def __init__(self, command: str, cwd: Path) -> None:
        self._command = command
        self._raw_cwd = cwd
        self._cwd: Path | None = resolve_cwd(cwd)
        self._read_paths: set[Path] = set()
        self._write_paths: set[Path] = set()
        self._unresolved: list[tuple[str, bool]] = []
        self._mutating = False
        self._complete = True
        self._reason: str | None = None
        self._forbidden: str | None = None
        self._dangerous = False
        self._saw_command = False
        self._vars: dict[str, str] = {}

    def _mark_incomplete(self, reason: str) -> None:
        self._complete = False
        if self._reason is None:
            self._reason = reason

    def _mark_forbidden(self, reason: str) -> None:
        if self._forbidden is None:
            self._forbidden = reason

    def _mark_dangerous(self) -> None:
        self._dangerous = True

    def _add_unresolved(self, raw: str, *, write: bool) -> None:
        self._unresolved.append((raw, write))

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
            risk = RiskLevel.FORBIDDEN
        elif self._dangerous:
            risk = RiskLevel.DANGEROUS
        elif self._mutating:
            risk = RiskLevel.MUTATING
        else:
            risk = RiskLevel.SAFE
        permission = Permission(ActionType.EXECUTE, risk)
        cwd_value = self._cwd if self._cwd is not None else self._raw_cwd
        reach = PathReach(
            read=tuple(sorted(self._read_paths - self._write_paths, key=str)),
            write=tuple(sorted(self._write_paths, key=str)),
            unresolved_read=tuple(dict.fromkeys(
                raw for raw, write in self._unresolved if not write
            )),
            unresolved_write=tuple(dict.fromkeys(
                raw for raw, write in self._unresolved if write
            )),
            cwd=cwd_value,
            complete=self._complete,
        )
        return ShellAnalysis(
            permission=permission,
            reach=reach,
            mutating=self._mutating,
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

        Simple literal assignments are remembered so a later ``$NAME``
        resolves to the concrete word.  Whether an assignment binds is
        read off the node's placement (:meth:`_assignment_binds`); scopes
        that isolate environment changes (substitutions, pipelines) swap
        ``_vars`` for a copy before descending and restore the captured
        outer scope on return, and unsupported syntax clears the scope
        afterward because the construct may have changed shell state.
        """
        node_type = node.type
        outer_vars = self._vars
        isolate = node_type in _ISOLATED_SCOPE_TYPES
        pipeline = node_type == "pipeline"
        unsupported = False
        if node_type == "&":
            self._mark_incomplete("background command")
            self._mark_forbidden("background execution (&)")
            self._vars.clear()
        elif node_type == "command":
            self._analyze_command(node)
        elif node_type in _REDIRECT_NODE_TYPES:
            self._apply_redirect(node)
        elif node_type == "variable_assignment":
            self._mark_incomplete("variable assignment")
            self._mark_dangerous()
            if self._assignment_binds(node):
                self._bind_assignment(node)
        elif isolate:
            self._vars = dict(outer_vars)
        elif node.is_named and node_type not in _TRANSPARENT_NODE_TYPES:
            self._mark_incomplete(f"unsupported syntax: {node_type}")
            self._mark_dangerous()
            self._mutating = True
            unsupported = True
        for child in node.children:
            if pipeline:
                self._vars = dict(outer_vars)
            self._walk(child)
        if pipeline or isolate:
            self._vars = outer_vars
        if unsupported:
            self._vars.clear()

    def _assignment_binds(self, node: Node) -> bool:
        """Whether *node* updates the variable map.

        A prefix assignment on a command is invisible to that command's
        own expansion and does not persist, so its parent ``command``
        refuses it.  Anything under unsupported syntax may not run, may
        run repeatedly, or may alter shell state in ways not modeled, so
        it is not bound either.  A substitution boundary starts a fresh
        scope whose copy the walker already isolates — an assignment
        inside it binds normally.
        """
        current = node.parent
        while current is not None:
            if current.type == "command":
                return False
            if current.type in _ISOLATED_SCOPE_TYPES:
                return True
            if (
                current.is_named
                and current.type not in _TRANSPARENT_NODE_TYPES
            ):
                return False
            current = current.parent
        return True

    def _bind_assignment(self, node: Node) -> None:
        """Remember a standalone literal assignment for ``$NAME`` expansion."""
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = node_text(name_node)
        value_node = node.child_by_field_name("value")
        if value_node is None:
            self._vars.pop(name, None)
            return
        value = word_from_node(value_node, self._vars)
        if (
            value.dynamic
            or value.glob
            or not value.text
            or value.text.startswith("~")
            or any(
                char.isspace() or char in "*?["
                for char in value.text
            )
        ):
            self._vars.pop(name, None)
            return
        self._vars[name] = value.text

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
        if name_node is None:
            self._mark_incomplete("missing command name")
            self._mark_dangerous()
            return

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

        command_word = word_from_node(name_node, self._vars)
        if command_word.dynamic:
            self._mark_incomplete("dynamic command name")
            self._mark_dangerous()
            self._mutating = True
            self._add_unresolved(command_word.raw, write=True)
            return
        command_text = command_word.text
        base = command_text.rsplit("/", 1)[-1]
        if base in _FORBIDDEN_COMMANDS:
            self._mark_forbidden(f"background command '{base}'")

        words = [
            word_from_node(child, self._vars) for child in argument_nodes
        ]
        has_substitution = any(word.substitution for word in words)
        if has_substitution:
            self._mark_dangerous()
            self._mark_incomplete("command substitution")
            self._mutating = True
        dynamic_words = [word for word in words if word.dynamic]
        if dynamic_words:
            self._mark_incomplete("dynamic argument")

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
        for word in effect.read_paths:
            self._record_word(word, write=False)
        for word in effect.write_paths:
            self._record_word(word, write=True)
        for word in dynamic_words:
            self._add_unresolved(word.raw, write=self._mutating)

    # ------------------------------------------------------------------
    # Path recording and redirections
    # ------------------------------------------------------------------

    def _record_word(self, word: Word, *, write: bool) -> None:
        if word.dynamic:
            self._mark_incomplete("dynamic path")
            self._add_unresolved(word.raw, write=write)
            return
        if word.glob:
            self._mark_incomplete("glob")
            path = absolute_path(
                word.text, cwd=self._cwd, expand_tilde=True,
            )
            if path is None:
                self._add_unresolved(word.raw, write=write)
                return
            for match in glob_matches(path):
                self._add_resolved(match, write=write)
            return
        path = absolute_path(
            word.text, cwd=self._cwd, expand_tilde=not word.quoted,
        )
        if path is None:
            self._mark_incomplete("unresolvable path")
            self._add_unresolved(word.raw, write=write)
            return
        if write:
            self._write_paths.add(path)
        else:
            self._read_paths.add(path)

    def _add_resolved(self, path: Path, *, write: bool) -> None:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError, ValueError):
            self._add_unresolved(str(path), write=write)
            return
        if write:
            self._write_paths.add(resolved)
        else:
            self._read_paths.add(resolved)

    def _apply_redirect(self, node: Node) -> None:  # noqa: C901
        if node.type == "heredoc_redirect":
            self._mark_incomplete("heredoc")
            return
        if node.type == "herestring_redirect":
            destination = next(
                (child for child in node.children if child.is_named), None,
            )
            if destination is not None:
                word = word_from_node(destination, self._vars)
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
        word = word_from_node(destination, self._vars)
        if word.substitution:
            self._mark_dangerous()
            self._mark_incomplete("redirect substitution")
        if operator in _WRITE_REDIRECT_OPS:
            self._mutating = True
            self._record_word(word, write=True)
        elif operator in _READ_REDIRECT_OPS:
            self._record_word(word, write=False)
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
    """Classify a shell command's inherent permission — ``EXECUTE`` at the
    risk its analysis found.

    Rules:
    1. Malformed/empty commands and unsupported constructs are dangerous.
    2. Command substitutions and unparseable syntax are dangerous.
    3. Every simple command must be in the known-safe set, with git and
       interpreter segments checked for mutating/executing forms.
    4. Unknown commands or options default to dangerous.
    """
    return analyze_shell_command(command, Path.cwd()).permission

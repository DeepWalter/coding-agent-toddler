"""Shell word decoding: tree-sitter nodes to :class:`Word` values."""

from __future__ import annotations

from tree_sitter import Node

from toddler.tools.builtin.shell.analysis.models import Word

__all__ = [
    "node_text",
    "word_from_node",
    "literal_word",
    "sed_literal_word",
]

_GLOB_CHARS = "*?["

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


def node_text(node: Node) -> str:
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


def word_from_node(node: Node) -> Word:
    raw = node_text(node)
    node_type = node.type

    if node_type == "command_name":
        parts = [
            word_from_node(child)
            for child in node.children
            if child.type != "comment"
        ]
        if len(parts) == 1:
            return parts[0]
        return _combine_words(parts, raw)

    if node_type == "word":
        text = _decode_unquoted(raw)
        if _has_brace_expansion(text):
            return Word(
                text=raw, raw=raw, dynamic=True,
                substitution=False, quoted=False,
            )
        return Word(
            text=text,
            raw=raw,
            glob=_raw_has_glob(raw),
        )

    if node_type == "raw_string":
        inner = raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] == "'" else raw
        return Word(text=inner, raw=raw, quoted=True)

    if node_type == "string":
        if _has_node_type(node, _DYNAMIC_NODE_TYPES):
            return _dynamic_word(node, raw)
        inner = raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] == '"' else raw
        return Word(
            text=_decode_double_quoted(inner),
            raw=raw,
            quoted=True,
        )

    if node_type in _DYNAMIC_NODE_TYPES or node_type in {
        "simple_expansion", "expansion",
    }:
        return _dynamic_word(node, raw)

    if node_type == "concatenation":
        parts = [word_from_node(child) for child in node.children]
        return _combine_words(parts, raw)

    if node_type in {"number", "integer", "file_descriptor"}:
        return Word(text=raw, raw=raw, quoted=True)

    if _has_node_type(node, _DYNAMIC_NODE_TYPES):
        return _dynamic_word(node, raw)
    return Word(text=raw, raw=raw, quoted=True)


def _dynamic_word(node: Node, raw: str) -> Word:
    return Word(
        text=raw,
        raw=raw,
        dynamic=True,
        substitution=_has_node_type(node, _SUBSTITUTION_NODE_TYPES),
    )


def _combine_words(parts: list[Word], raw: str) -> Word:
    if not parts:
        return Word(text="", raw=raw, quoted=True)
    if any(part.dynamic for part in parts):
        return Word(
            text=raw,
            raw=raw,
            dynamic=True,
            substitution=any(part.substitution for part in parts),
        )
    text = "".join(part.text for part in parts)
    return Word(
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


def literal_word(value: str) -> Word:
    return Word(
        text=value,
        raw=value,
        glob=any(char in value for char in _GLOB_CHARS),
    )


def sed_literal_word(value: str) -> Word:
    """A filename written inside a sed script (no shell expansion)."""
    return Word(text=value, raw=value, quoted=True)

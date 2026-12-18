"""Path resolution and glob helpers for shell analysis."""

from __future__ import annotations

from itertools import islice
from pathlib import Path

from toddler.tools.builtin.shell.analysis.models import Word

__all__ = [
    "glob_matches",
    "looks_like_path",
    "resolve_cwd",
    "absolute_path",
    "resolve_text",
]

_GLOB_LIMIT = 200


def glob_matches(path: Path) -> list[Path]:
    try:
        return list(islice(path.parent.glob(path.name), _GLOB_LIMIT))
    except (OSError, ValueError):
        return []


def looks_like_path(word: Word, cwd: Path | None) -> bool:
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


def resolve_cwd(cwd: Path) -> Path | None:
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


def absolute_path(
    text: str, *, cwd: Path | None, expand_tilde: bool,
) -> Path | None:
    if not text or text == "-":
        return None
    try:
        path = Path(text)
        if expand_tilde and not path.is_absolute():
            path = path.expanduser()
        if not path.is_absolute():
            if cwd is None:
                return None
            path = cwd / path
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def resolve_text(text: str, *, base: Path | None) -> Path | None:
    try:
        path = Path(text)
        if not path.is_absolute():
            if base is None:
                return None
            path = base / path
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None

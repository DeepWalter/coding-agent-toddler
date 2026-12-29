"""Shared utilities for the tool layer.

Helpers used by tools and the permission policy that are not themselves
tools or policy: path handling today, and other small utilities the tool
boundary needs.  Each helper's docstring states the question it answers,
so related helpers can share this module without overlapping in name or
purpose.
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "display_path",
    "expand_path",
    "normalize_path",
    "resolve_path",
]


def expand_path(
    value: str | os.PathLike[str] | None,
    *,
    base: Path | None = None,
) -> Path | None:
    """*value* as an absolute path with ``~`` expanded, or ``None``.

    A relative value is joined to *base* when one is given, and left to
    the process working directory otherwise (what the tools themselves
    do).  Unusable input answers ``None`` rather than raising: a
    classifier runs on model-authored arguments before the call is
    dispatched, and an empty string, a NUL or a ``~nosuchuser`` must not
    take the run down.  ``None`` is not a hole — the caller reads it as
    outside every scope.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        path = Path(value).expanduser()
    except (RuntimeError, ValueError):
        return None
    if base is not None and not path.is_absolute():
        path = base / path
    return path


def resolve_path(
    value: str | os.PathLike[str] | None,
    *,
    base: Path | None = None,
) -> Path | None:
    """What a call naming *value* would open — symlinks followed."""
    path = expand_path(value, base=base)
    if path is None:
        return None
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def normalize_path(
    value: str | os.PathLike[str] | None,
    *,
    base: Path | None = None,
) -> Path | None:
    """How *value* was written — no symlink followed.

    :func:`resolve_path` answers what a call would open; this answers
    what it names.  Both are asked about the restricted list: a path
    listed as restricted stays restricted once it has been swapped for a
    symlink pointing elsewhere, which the resolved reading alone would
    report as merely external.
    """
    path = expand_path(value, base=base)
    if path is None:
        return None
    return Path(os.path.normpath(path))


def display_path(value: str | os.PathLike[str]) -> Path:
    """*value* as an absolute path with the links left where they are.

    What a tool opens is the resolved path; what a message should name is
    the path the caller wrote.  On macOS whole trees differ between the
    two — ``/tmp`` is ``/private/tmp``, ``/home`` is
    ``/System/Volumes/Data/home`` — and someone looking for the file they
    named is served better by the spelling they used.

    A path whose ``..`` stands after a link is the exception, and is
    resolved: the kernel reads ``link/..`` as the parent of what the link
    points at, not of the link, so the spelling as written would name a
    file the call never touches.
    """
    try:
        path = Path(value).expanduser()
    except (RuntimeError, ValueError):
        # ``~user`` for a user this machine has not got, or a NUL — the
        # caller's own handling refuses it; there is nothing to name.
        return Path(str(value))
    if ".." in path.parts:
        return path.resolve()
    return Path(os.path.abspath(path))

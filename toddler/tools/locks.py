"""Path-based mutation locks — serialize overlapping mutating tool calls.

Two calls in one assistant message can execute at the same time when the
user backgrounds a running call.  This module decides when their paths
overlap and holds a reservation until the earlier call finishes, so the
same file is never mutated concurrently in-process.

A reservation covers a path and everything beneath it: a git repository
or shell working directory therefore conflicts with a file write inside
it, while sibling files remain disjoint.  ``None`` is an exclusive
reservation for a call whose reach cannot be narrowed, and conflicts with
every other reservation.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path

from toddler.tools.builtin import EXPANSION_MARK

__all__ = [
    "PathLockTable",
    "resolve_lock_paths",
]


def resolve_lock_paths(
    paths: Iterable[Path | str | None],
) -> tuple[Path, ...] | None:
    """Canonical lock keys for *paths*, or ``None`` if one cannot be placed.

    Paths are expanded and resolved the way the tools open them, so a
    symlink alias and its target share one key.  A path still carrying the
    shell's expansion marker is not a path anyone can place: the caller
    treats ``None`` as exclusive reach.  An empty iterable returns an empty
    tuple; the manager turns that into exclusive reach for a mutating call.
    """
    resolved: set[Path] = set()
    for path in paths:
        if path is None:
            continue
        text = str(path)
        if EXPANSION_MARK in text:
            return None
        try:
            resolved.add(Path(text).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            return None
    return tuple(sorted(resolved, key=str))


class PathLockTable:
    """Async reservations over filesystem paths.

    The table lives on one event loop and is owned by one
    :class:`~toddler.tools.manager.ToolManager`.  It stores only active
    reservations and waiters, so there is no per-path lock cache to clean
    up.

    Acquisition waits until none of the requested paths overlaps an active
    reservation, then records the whole request at once.  A call holds
    nothing while waiting, so multi-path calls cannot deadlock and a
    cancelled waiter leaves no entry behind.  Release is synchronous, so
    it cannot be interrupted by task cancellation.
    """

    def __init__(self) -> None:
        self._active: dict[object, tuple[Path, ...] | None] = {}
        self._waiters: set[asyncio.Future[None]] = set()

    @staticmethod
    def _paths_overlap(first: Path, second: Path) -> bool:
        """Whether one resolved path equals or contains the other."""
        return (
            first == second
            or first in second.parents
            or second in first.parents
        )

    def _conflicts(self, requested: tuple[Path, ...] | None) -> bool:
        """Whether *requested* overlaps any active reservation."""
        for active in self._active.values():
            if requested is None or active is None:
                return True
            if any(
                self._paths_overlap(first, second)
                for first in active
                for second in requested
            ):
                return True
        return False

    async def _wait_for_change(self) -> None:
        """Wait until a reservation is released or the task is cancelled."""
        waiter = asyncio.get_running_loop().create_future()
        self._waiters.add(waiter)
        try:
            await waiter
        finally:
            self._waiters.discard(waiter)

    def _notify_waiters(self) -> None:
        """Wake every waiter so each can re-check its paths."""
        for waiter in list(self._waiters):
            if not waiter.done():
                waiter.set_result(None)

    @asynccontextmanager
    async def acquire(
        self, paths: Iterable[Path] | None,
    ) -> AsyncIterator[None]:
        """Reserve *paths* (or exclusive reach for ``None``) until exit.

        *paths* must already be canonical resolved paths; use
        :func:`resolve_lock_paths` for raw tool paths.
        """
        requested = (
            None
            if paths is None
            else tuple(sorted(set(paths), key=str))
        )
        if requested == ():
            yield
            return
        token = object()
        while self._conflicts(requested):
            await self._wait_for_change()
        self._active[token] = requested
        try:
            yield
        finally:
            self._active.pop(token, None)
            self._notify_waiters()

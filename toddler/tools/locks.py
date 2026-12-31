"""Path-based execution locks — readers share, writers exclude.

Two calls in one assistant message can execute at the same time when the
user backgrounds a running call.  This module decides when their reach
overlaps and holds a reservation until the earlier call finishes, so a
file is never written while another call reads or writes it.

A reservation covers a path and everything beneath it: a git repository
or shell working directory therefore conflicts with a file write inside
it, while sibling files remain disjoint.  Read reservations share with
each other and conflict only with writes; a call whose reach includes an
unresolved read carries a global read barrier (conflicts with every
write, shares with reads), and one with an unresolved write is
``exclusive`` (conflicts with every reservation, reads included).
Admission is first-come among conflicting requests: a new request waits
behind an earlier pending request it conflicts with, so a stream of
readers cannot starve a queued writer, while requests over disjoint
paths still proceed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from toddler.tools.builtin import EXPANSION_MARK
from toddler.tools.policy import ActionType, Permission
from toddler.tools.reach import PathReach

__all__ = [
    "LockRequest",
    "PathLockTable",
    "resolve_lock_request",
]


@dataclass(eq=False)
class _Pending:
    """A request waiting for admission, in arrival order."""

    request: LockRequest


@dataclass(frozen=True)
class LockRequest:
    """What one call reserves in the lock table.

    ``reads`` and ``writes`` are canonical resolved paths.  ``read_any``
    marks an unresolved read reach — it conflicts with every write but
    shares with reads.  ``exclusive`` marks an unresolved write reach —
    it conflicts with every reservation, reads included.
    """

    reads: tuple[Path, ...] = ()
    writes: tuple[Path, ...] = ()
    read_any: bool = False
    exclusive: bool = False

    @property
    def empty(self) -> bool:
        """Whether this request reserves nothing."""
        return not (
            self.reads or self.writes or self.read_any or self.exclusive
        )


def _resolve_side(
    paths: tuple[Path, ...],
) -> tuple[tuple[Path, ...], bool]:
    """Canonical lock keys for *paths*, and whether any could not be placed.

    Paths are expanded and resolved the way the tools open them, so a
    symlink alias and its target share one key.  A path still carrying
    the shell's expansion marker is not a path anyone can place.
    """
    resolved: set[Path] = set()
    for path in paths:
        text = str(path)
        if EXPANSION_MARK in text:
            return (), True
        try:
            resolved.add(Path(text).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            return (), True
    return tuple(sorted(resolved, key=str)), False


def resolve_lock_request(
    permission: Permission,
    reach: PathReach,
) -> LockRequest:
    """Turn one call's *permission* and *reach* into a lock request.

    Concrete read and write paths are resolved so symlink aliases share
    one key.  An unresolved read token becomes a shared read barrier; an
    unresolved write token makes the request exclusive.  An incomplete
    reach is widened to its ``cwd`` fallback on the side the call writes
    or reads.  A writing call with no placeable path at all takes an
    exclusive reservation.
    """
    reads, read_unknown = _resolve_side(reach.read)
    writes, write_unknown = _resolve_side(reach.write)
    read_any = bool(reach.unresolved_read) or read_unknown
    exclusive = bool(reach.unresolved_write) or write_unknown
    writing = (
        exclusive
        or permission.action is ActionType.WRITE
        or bool(writes)
    )
    if not reach.complete and reach.cwd is not None:
        cwd, cwd_failed = _resolve_side((reach.cwd,))
        if cwd_failed:
            exclusive = True
        elif writing or (
            permission.action is ActionType.EXECUTE
            and permission.is_mutating
            and not read_any
        ):
            writes = tuple(sorted({*writes, *cwd}, key=str))
        else:
            reads = tuple(sorted({*reads, *cwd}, key=str))
    if writes:
        write_keys = set(writes)
        reads = tuple(path for path in reads if path not in write_keys)
    if writing and not (reads or writes or read_any or exclusive):
        exclusive = True
    return LockRequest(
        reads=reads,
        writes=writes,
        read_any=read_any,
        exclusive=exclusive,
    )


class PathLockTable:
    """Async reservations over filesystem paths.

    The table lives on one event loop and is owned by one
    :class:`~toddler.tools.manager.ToolManager`.  It stores only active
    reservations and waiters, so there is no per-path lock cache to clean
    up.

    Acquisition waits until the request is compatible with every active
    reservation, then records the whole request at once.  A call holds
    nothing while waiting, so multi-path calls cannot deadlock and a
    cancelled waiter leaves no entry behind.  Release is synchronous, so
    it cannot be interrupted by task cancellation.
    """

    def __init__(self) -> None:
        self._active: dict[object, LockRequest] = {}
        self._pending: list[_Pending] = []
        self._waiters: set[asyncio.Future[None]] = set()

    @staticmethod
    def _paths_overlap(first: Path, second: Path) -> bool:
        """Whether one resolved path equals or contains the other."""
        return (
            first == second
            or first in second.parents
            or second in first.parents
        )

    def _conflicts_with(
        self, requested: LockRequest, active: LockRequest,
    ) -> bool:
        """Whether two reservations cannot be held at once."""
        if requested.exclusive or active.exclusive:
            return True
        if (
            (requested.read_any and active.writes)
            or (active.read_any and requested.writes)
        ):
            return True
        if any(
            self._paths_overlap(write, read)
            for write in requested.writes
            for read in active.reads
        ):
            return True
        if any(
            self._paths_overlap(read, write)
            for read in requested.reads
            for write in active.writes
        ):
            return True
        return any(
            self._paths_overlap(first, second)
            for first in requested.writes
            for second in active.writes
        )

    def _conflicts(self, requested: LockRequest) -> bool:
        """Whether *requested* conflicts with any active reservation."""
        return any(
            self._conflicts_with(requested, active)
            for active in self._active.values()
        )

    def _admissible(self, pending: _Pending) -> bool:
        """Whether *pending* may enter now.

        It must be compatible with every active reservation and must not
        conflict with a request already waiting ahead of it — conflicting
        admission is first-come, so new readers cannot overtake a queued
        writer, while requests over disjoint paths still proceed.
        """
        if self._conflicts(pending.request):
            return False
        for earlier in self._pending:
            if earlier is pending:
                break
            if self._conflicts_with(pending.request, earlier.request):
                return False
        return True

    async def _wait_for_change(self) -> None:
        """Wait until a reservation is released or the task is cancelled."""
        waiter = asyncio.get_running_loop().create_future()
        self._waiters.add(waiter)
        try:
            await waiter
        finally:
            self._waiters.discard(waiter)

    def _notify_waiters(self) -> None:
        """Wake every waiter so each can re-check its request."""
        for waiter in list(self._waiters):
            if not waiter.done():
                waiter.set_result(None)

    @asynccontextmanager
    async def acquire(
        self, request: LockRequest,
    ) -> AsyncIterator[None]:
        """Hold *request* until exit.

        An empty request yields without recording anything; an exclusive
        request waits for every active reservation and blocks every new
        one until it is released.  A request that conflicts with an
        earlier waiter queues behind it; cancelling a waiter removes it
        from the queue and wakes the requests that were queued behind it.
        """
        if request.empty:
            yield
            return
        pending = _Pending(request)
        self._pending.append(pending)
        try:
            while not self._admissible(pending):
                await self._wait_for_change()
        except BaseException:
            self._pending.remove(pending)
            self._notify_waiters()
            raise
        self._pending.remove(pending)
        token = object()
        self._active[token] = request
        try:
            yield
        finally:
            self._active.pop(token, None)
            self._notify_waiters()

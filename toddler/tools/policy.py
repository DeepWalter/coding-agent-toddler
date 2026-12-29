"""Permission and file-scope policy — what may run, and where it may reach.

A tool answers two questions about a call: its inherent permission — the
action it performs (read, write, execute, interact) and the risk it
carries — and the paths it would touch.  :class:`PermissionManager` answers
the rest.  It owns the session's :class:`FileScopePolicy`, places the
reported paths, raises the risk to the floor the scope demands, and
decides what the elevated permission means under the live
:class:`PermissionMode`.  The gate asks it about every call, and this
module is the only place any of those answers is decided.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum, IntEnum
from pathlib import Path
from typing import TYPE_CHECKING

from toddler.tools.builtin import EXPANSION_MARK

if TYPE_CHECKING:
    from toddler.tools.base import BaseTool

__all__ = [
    "ActionType",
    "Decision",
    "FileScope",
    "FileScopePolicy",
    "Permission",
    "PermissionManager",
    "PermissionMode",
    "RiskLevel",
    "display_path",
    "expand_path",
]


class ActionType(Enum):
    """What a tool call does.

    The action is one half of a :class:`Permission`; the risk is the other.

    * ``INTERACT`` asks the user for input rather than touching the world, and
    always pauses for it.
    """

    READ = "read"           # read files or inspect state
    WRITE = "write"         # mutate files or repository state
    EXECUTE = "execute"     # run a shell command
    INTERACT = "interact"   # ask the user — input, always paused


class RiskLevel(IntEnum):
    """How risky a call is — ordered from least to most.

    The values are ranks, so comparison and ``max`` pick the stricter level;
    only their order is meaningful. ``SAFE`` is auto-approved: reads and calls
    that replace nothing, such as creating a new file; ``MUTATING`` changes
    existing workspace state; ``DANGEROUS`` always needs confirmation;
    ``FORBIDDEN`` is refused outright with no prompt.
    """

    SAFE = 0
    MUTATING = 1
    DANGEROUS = 2
    FORBIDDEN = 3


@dataclass(frozen=True)
class Permission:
    """A tool call's permission: its action and its inherent risk.

    Both are what the tool declares about the call itself.  How far the
    call reaches is extrinsic — placed by :class:`PermissionManager`
    against the session's file scope, which raises the risk before the
    mode decides.
    """

    action: ActionType
    risk: RiskLevel

    @property
    def is_mutating(self) -> bool:
        """Whether a call of this permission mutates existing state.

        The question the executor checkpoints and the lock table guards:
        a write or an execute mutates once its own risk is past ``SAFE``
        — overwriting a file, a mutating shell command, or a dangerous
        command (checkpointed conservatively).  Creating a new file
        replaces nothing, and a read or an interaction leaves nothing to
        undo.  A forbidden call never runs at all, so it is not counted.

        Read from the inherent permission alone: a scope elevation raises
        how the gate treats a call, not what the call does.
        """
        if self.risk is RiskLevel.FORBIDDEN:
            return False
        if self.action in (ActionType.WRITE, ActionType.EXECUTE):
            return self.risk >= RiskLevel.MUTATING
        return False


class FileScope(Enum):
    """Where the files of one tool call live.

    A permission says what a call does and how risky it is; a scope says
    how far it reaches.  The two together decide the gate, so a
    ``read_file`` of ``~/.ssh/id_rsa`` is not the same request as a
    ``read_file`` of a module in the workspace, though both are
    ``(ActionType.READ, RiskLevel.SAFE)``.
    """

    WORKSPACE = "workspace"     # inside the workspace — the agent's own ground
    EXTERNAL = "external"       # outside it — the user's call, never automatic
    RESTRICTED = "restricted"   # on the restricted list — never, at any risk


class PermissionMode(Enum):
    """Permission gating policy for tool execution.

    The mode reads the permission's ``(action, risk)`` pair — after the
    file scope has raised the risk — and auto-approves only the pairs it
    lists.

    ``MANUAL`` (the default) auto-approves ``(READ, SAFE)``,
    ``(WRITE, SAFE)`` and ``(EXECUTE, SAFE)`` and asks for everything
    else: mutating writes, mutating commands, and ``DANGEROUS`` calls.
    ``AUTO`` additionally auto-approves ``(WRITE, MUTATING)`` and
    ``(EXECUTE, MUTATING)``, leaving ``DANGEROUS`` to confirm.  Both
    apply to workspace files alone — the scope raises the risk before the
    mode sees it (external to ``DANGEROUS``, restricted to
    ``FORBIDDEN``), so a call that reaches outside asks, whatever the
    mode.  An ``INTERACT`` call asks in both modes: the pause is input,
    not a risk decision.  A ``FORBIDDEN`` call is refused outright in
    both modes, whatever its scope — it is banned, not a question.
    """

    MANUAL = "manual"
    AUTO = "auto"


class Decision(Enum):
    """What the gate does with one tool call.

    ``DENY`` is the one the user cannot overrule from the approval
    prompt: it is policy, not a question.
    """

    ALLOW = "allow"   # run it
    ASK = "ask"       # pause and let the user decide
    DENY = "deny"     # refused outright, whatever the mode


# ---------------------------------------------------------------------------
# File scope
# ---------------------------------------------------------------------------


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


def _resolve_path(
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


def _normalize_path(
    value: str | os.PathLike[str] | None,
    *,
    base: Path | None = None,
) -> Path | None:
    """How *value* was written — no symlink followed.

    :func:`_resolve_path` answers what a call would open; this answers
    what it names.  Both are asked about the restricted list: a path
    listed as restricted stays restricted once it has been swapped for a
    symlink pointing elsewhere, which the resolved reading alone would
    report as merely external.
    """
    path = expand_path(value, base=base)
    if path is None:
        return None
    return Path(os.path.normpath(path))


class FileScopePolicy:
    """Places a path — workspace, external, or restricted.

    One instance per session, built by
    :class:`~toddler.session.manager.SessionManager` from the working
    directory and the configured restricted list, and owned by the
    session's :class:`PermissionManager`, which places the paths each
    tool reports.

    The workspace root and every restricted entry are expanded and
    resolved once, here, so all later comparisons are resolved against
    resolved: a root reached through a symlink (``/tmp`` on macOS) and a
    path spelled through the same link then compare equal.

    Parameters
    ----------
    workspace_root:
        The directory the agent works in.  It and everything beneath it
        are :attr:`FileScope.WORKSPACE`.
    restricted:
        Paths the agent may never touch — a file, or a directory and its
        whole subtree.  A relative entry names a path inside the
        workspace; ``~`` expands to home.
    """

    def __init__(
        self,
        workspace_root: Path | str,
        restricted: Iterable[str | os.PathLike[str]] = (),
    ) -> None:
        self._root = Path(workspace_root).expanduser().resolve()
        entries: list[Path] = []
        for entry in restricted:
            resolved = _resolve_path(entry, base=self._root)
            if resolved is not None:
                entries.append(resolved)
        self._restricted = tuple(entries)

    @classmethod
    def default(cls) -> FileScopePolicy:
        """A policy for the process working directory and the configured
        restricted paths.

        What a :class:`PermissionManager` answers with when it was handed
        no session policy — a bare manager in a test, a tool boundary with
        no session.  The config is imported here rather than at module
        level: importing ``toddler.config`` builds the settings singleton
        (and loads ``~/.toddler/.env``), and ``tools.policy`` is imported
        by nearly everything.
        """
        from toddler.config import defaults

        return cls(Path.cwd(), defaults.RESTRICTED_PATHS)

    @property
    def workspace_root(self) -> Path:
        """The directory the agent works in."""
        return self._root

    @property
    def restricted(self) -> tuple[Path, ...]:
        """The restricted entries, resolved."""
        return self._restricted

    def classify(self, path: str | os.PathLike[str] | None) -> FileScope:
        """The scope *path* lives in.

        ``RESTRICTED`` when it is a restricted entry or beneath one,
        ``WORKSPACE`` when it is the root or beneath it, ``EXTERNAL``
        otherwise — including when the path cannot be resolved at all,
        which asks rather than allows.

        A path still carrying a shell expansion (:data:`EXPANSION_MARK`)
        is ``EXTERNAL`` too: the shell would open a file the spelling does
        not name, so the only honest answer is to ask.  A restricted match
        still wins — a path the user listed is refused however it is
        spelled.
        """
        resolved = _resolve_path(path, base=self._root)
        if resolved is None:
            return FileScope.EXTERNAL
        if self._is_restricted(resolved):
            return FileScope.RESTRICTED
        # A restricted entry that is now a link out of the tree is still
        # the path the user listed, so the lexical reading is asked too.
        lexical = _normalize_path(path, base=self._root)
        if lexical is not None and self._is_restricted(lexical):
            return FileScope.RESTRICTED
        if EXPANSION_MARK in str(path):
            return FileScope.EXTERNAL
        if resolved == self._root or self._root in resolved.parents:
            return FileScope.WORKSPACE
        return FileScope.EXTERNAL

    def classify_many(
        self, paths: Iterable[str | os.PathLike[str] | None]
    ) -> FileScope:
        """The strictest scope among *paths*.

        Restricted beats external beats workspace: one restricted file
        in the list makes the whole call restricted, because the call
        would touch it.  No paths at all is :attr:`FileScope.WORKSPACE`
        — a call that names no file adds no file risk, and its inherent
        permission alone then decides.
        """
        scope = FileScope.WORKSPACE
        for path in paths:
            found = self.classify(path)
            if found is FileScope.RESTRICTED:
                return FileScope.RESTRICTED
            if found is FileScope.EXTERNAL:
                scope = FileScope.EXTERNAL
        return scope

    def restricted_match(
        self, paths: Iterable[str | os.PathLike[str] | None]
    ) -> Path | None:
        """The first path in *paths* that lands on a restricted entry.

        For the denial message, so a refusal can name what it refused
        rather than leaving the model to guess which argument was the
        problem.  Named as it was given, for the same reason messages
        read the written path everywhere else.
        """
        for path in paths:
            if self.classify(path) is FileScope.RESTRICTED:
                return Path(str(path))
        return None

    def _is_restricted(self, path: Path) -> bool:
        """Whether *path* is a restricted entry or beneath one."""
        return any(
            path == entry or entry in path.parents
            for entry in self._restricted
        )


# ---------------------------------------------------------------------------
# Permission manager
# ---------------------------------------------------------------------------

#: The least risk a call touching a scope carries.  A call's own risk is
#: what the tool declares; the scope is the floor for how far it reaches:
#: outside the workspace nothing is automatic — ``DANGEROUS`` is never
#: auto-approved in any mode — and a restricted path is refused outright.
_SCOPE_FLOOR: dict[FileScope, RiskLevel] = {
    FileScope.WORKSPACE: RiskLevel.SAFE,
    FileScope.EXTERNAL: RiskLevel.DANGEROUS,
    FileScope.RESTRICTED: RiskLevel.FORBIDDEN,
}

#: The permission pairs each mode auto-approves inside the workspace.
#: Anything not listed asks; ``FORBIDDEN`` is denied before the table.
_SAFE_PERMISSIONS: frozenset[Permission] = frozenset({
    Permission(ActionType.READ, RiskLevel.SAFE),
    Permission(ActionType.WRITE, RiskLevel.SAFE),
    Permission(ActionType.EXECUTE, RiskLevel.SAFE),
})
_AUTO_APPROVED: dict[PermissionMode, frozenset[Permission]] = {
    PermissionMode.MANUAL: _SAFE_PERMISSIONS,
    PermissionMode.AUTO: _SAFE_PERMISSIONS | {
        Permission(ActionType.WRITE, RiskLevel.MUTATING),
        Permission(ActionType.EXECUTE, RiskLevel.MUTATING),
    },
}


class PermissionManager:
    """The gating policy — what a permission reaching a scope decides.

    Owns the session's :class:`FileScopePolicy`: a tool reports the paths
    its call names (:meth:`~toddler.tools.base.BaseTool.get_scope_paths`)
    and this is the only place they are placed.  Stateless about the mode:
    the caller passes the agent's live :class:`PermissionMode` into every
    :meth:`decide`, so the policy can be shared without mirroring the
    agent state.  The loop's gate is the only caller, and it is the only
    thing standing between a tool call and its execution.
    """

    def __init__(self, scope_policy: FileScopePolicy | None = None) -> None:
        """Store the session's file-scope policy.

        A manager built without one — a bare test, a boundary with no
        session — falls back to the process working directory on first
        use, through :attr:`scope_policy`.
        """
        self._scope_policy = scope_policy

    @property
    def scope_policy(self) -> FileScopePolicy:
        """The policy that places a call's files.

        Built on first use when none was handed in, for the process
        working directory and the configured restricted paths.  Lazy for
        the same reason :meth:`FileScopePolicy.default` imports its config
        lazily: constructing a manager must not build the settings
        singleton.
        """
        if self._scope_policy is None:
            self._scope_policy = FileScopePolicy.default()
        return self._scope_policy

    def classify(
        self, paths: Iterable[str | os.PathLike[str] | None]
    ) -> FileScope:
        """The strictest scope among *paths* — one call's reach."""
        return self.scope_policy.classify_many(paths)

    def elevate(self, perm: Permission, scope: FileScope) -> Permission:
        """*perm* with its risk raised to the floor *scope* demands.

        The action is the call's own and is kept; the risk is the
        stricter of the call's inherent risk and the scope's floor.  An
        external call carries at least ``DANGEROUS`` — never auto-approved
        in any mode — and a restricted path carries ``FORBIDDEN``,
        refused outright.
        """
        floor = _SCOPE_FLOOR[scope]
        if perm.risk >= floor:
            return perm
        return Permission(perm.action, floor)

    def decide(
        self,
        perm: Permission,
        scope: FileScope,
        mode: PermissionMode,
    ) -> Decision:
        """What to do with a call of permission *perm* reaching *scope*.

        *mode* is the agent's live gating mode, read from its state.

        This is the **single source of truth** for the gating policy —
        no mirrored logic to keep in sync.

        The scope first raises the risk through :meth:`elevate`; what
        remains is read in order.  A ``FORBIDDEN`` risk — the call's own
        ban or a restricted path — is refused whatever the mode — ``READ``
        included, ``AUTO`` included — and no approval lifts it: it is
        policy, not a question.  An ``INTERACT`` call is read next and
        asks whatever the mode: the pause is input, not a risk decision —
        the call reads the user, not the filesystem.  Otherwise the
        elevated permission is read against the mode's auto-approved
        pairs.  Reaching outside the workspace is never automatic either,
        though for a different reason: how far past the ground the agent
        was given is the user's decision to make, and the answer to an
        unmade decision is to ask.  Inside the workspace the mode's pairs
        hold, with ``AUTO`` adding ``WRITE`` and ``EXECUTE`` at
        ``MUTATING`` risk.
        """
        effective = self.elevate(perm, scope)
        if effective.risk is RiskLevel.FORBIDDEN:
            return Decision.DENY
        if effective.action is ActionType.INTERACT:
            return Decision.ASK
        if effective in _AUTO_APPROVED[mode]:
            return Decision.ALLOW
        # Any pair the mode does not list — ``DANGEROUS`` in both modes,
        # a write under ``MANUAL``, and any combination a later tool
        # introduces — has to ask before it may run.
        return Decision.ASK

    def blocked_message(
        self,
        tool: BaseTool,
        params: dict,
        *,
        permission: Permission | None = None,
    ) -> str:
        """What a call refused with :attr:`Decision.DENY` reports.

        It reaches the model as the call's result and stays in the
        transcript, so it names what was refused and says that retrying
        is pointless — a bare refusal invites the same call, spelled
        differently.  A call whose inherent risk is ``FORBIDDEN`` is
        refused by its own permission: the tool names the banned
        construct, since there is no path to name.
        """
        if permission is not None and permission.risk is RiskLevel.FORBIDDEN:
            reason = tool.forbidden_reason(**params) or "forbidden by policy"
            return (
                f"Blocked: {tool.summarize_call(**params)} is forbidden: "
                f"{reason}. The call was not executed and cannot be "
                "approved — tell the user what you need to do instead."
            )
        match = self.scope_policy.restricted_match(
            tool.get_scope_paths(**params)
        )
        where = f"'{match}'" if match is not None else "a restricted path"
        return (
            f"Blocked: {tool.summarize_call(**params)} touches {where}, "
            f"which is restricted and cannot be read or written. The call "
            f"was not executed and cannot be approved — tell the user this "
            f"path is off-limits instead of retrying it."
        )

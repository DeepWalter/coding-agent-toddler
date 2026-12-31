"""Git tools — status, diff, log, commit, and branch operations.

Shared behaviour lives in this module's helpers: every command runs under
``LC_ALL=C`` so its messages are always English and classifiable, and every
stdout is capped by :func:`_truncate` before it reaches the model.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import TYPE_CHECKING

from toddler.tools.base import BaseTool, CallAnalysis, ToolResult
from toddler.tools.policy import ActionType, Permission, RiskLevel
from toddler.tools.registry import TOOL_CATALOG

if TYPE_CHECKING:
    from toddler.agent.state import AgentState

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


async def _git(
    *args: str,
    cwd: str | None = None,
    timeout: int = 30,
) -> tuple[str, str, int]:
    """Run a git command and return ``(stdout, stderr, returncode)``."""
    cmd = ["git", *args]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        # C locale — a localized git would answer in a language the rest of
        # the model's context is not in, and error text that a caller wants
        # to classify (toddler.web.git sniffs git's messages) would miss.
        env={**os.environ, "LC_ALL": "C"},
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise TimeoutError(
            f"git {' '.join(args)} timed out"
        ) from exc
    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")
    return stdout, stderr, proc.returncode or 0


def _resolve_repo_path(repo_path: str | None) -> str:
    """Resolve the repo path, defaulting to cwd."""
    return (
        str(Path(repo_path).expanduser().resolve())
        if repo_path
        else os.getcwd()
    )


def _git_error(tool_name: str, stderr: str, returncode: int) -> ToolResult:
    """Build a standard error result for git failures."""
    return ToolResult(
        tool_name=tool_name,
        success=False,
        output="",
        error=stderr.strip() or f"git exited with code {returncode}",
    )


#: Char cap for a git tool's output.  A diff of a large refactor, or a
#: status listing a tree of untracked files, would otherwise arrive whole
#: and fill the context window in one call.  Matches the shell tool's
#: default, so both surfaces cut at the same size.
_MAX_OUTPUT = 50_000


def _truncate(text: str) -> str:
    """Cut *text* to :data:`_MAX_OUTPUT`, saying how much was cut."""
    if len(text) <= _MAX_OUTPUT:
        return text
    return (
        text[:_MAX_OUTPUT]
        + f"\n\n... (truncated {len(text) - _MAX_OUTPUT} chars)"
    )


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


class _RepoScopedTool(BaseTool):
    """A git tool's reach is one repository.

    Each of them runs in the repo ``repo_path`` names and falls back to
    the working directory when it is omitted — exactly what
    :func:`_resolve_repo_path` reads at execution time — so the gate has
    to place that same directory rather than nothing.  A pathspec such as
    ``git diff -- <target>`` only narrows what is read *inside* the repo,
    so the repo is the reach either way.
    """

    path_params = ("repo_path",)

    def analyze_call(self, **kwargs) -> CallAnalysis:
        return super().analyze_call(
            repo_path=kwargs.get("repo_path") or Path.cwd()
        )


# ---------------------------------------------------------------------------
# GitStatus
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class GitStatus(_RepoScopedTool):
    """Show the working tree status."""

    name = "git_status"
    description = (
        "Show the working tree status — staged, unstaged, and untracked "
        "files.  Use ``repo_path`` to target a specific repo (defaults to "
        "current directory)."
    )
    parameters = {
        "type": "object",
        "properties": {
            "repo_path": {
                "type": "string",
                "description": "Optional path to the git repository.",
            },
        },
    }

    permission = Permission(ActionType.READ, RiskLevel.SAFE)

    #: A git read touches nothing; the loop may continue while it runs.
    backgroundable = True

    async def execute(
        self,
        repo_path: str | None = None,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        cwd = _resolve_repo_path(repo_path)
        try:
            stdout, stderr, rc = await _git("status", "--short", cwd=cwd)
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git status timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=_truncate(stdout.strip()) or "Working tree clean.",
            metadata={"repo_path": cwd},
        )

    def summarize_call(self, **kwargs) -> str:  # noqa: ARG002
        return "git_status()"


# ---------------------------------------------------------------------------
# GitDiff
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class GitDiff(_RepoScopedTool):
    """Show changes between commits, the index, or the working tree."""

    name = "git_diff"
    description = (
        "Show changes in the working tree, index, or between commits. "
        "Use ``staged`` to show staged changes only. "
        "Use ``target`` for a specific file or directory. "
        "Use ``commit`` to diff against a specific ref (e.g. ``HEAD~1``)."
    )
    parameters = {
        "type": "object",
        "properties": {
            "repo_path": {
                "type": "string",
                "description": "Optional path to the git repository.",
            },
            "staged": {
                "type": "boolean",
                "description": "Show staged changes only (``--staged``).",
                "default": False,
            },
            "target": {
                "type": "string",
                "description": "Optional file or directory to restrict the diff to.",  # noqa: E501
            },
            "commit": {
                "type": "string",
                "description": (
                    "Optional commit-ish to diff against "
                    "(e.g. ``HEAD~1``, ``main``)."
                ),
            },
        },
    }

    permission = Permission(ActionType.READ, RiskLevel.SAFE)

    #: A git read touches nothing; the loop may continue while it runs.
    backgroundable = True

    async def execute(
        self,
        repo_path: str | None = None,
        staged: bool = False,
        target: str | None = None,
        commit: str | None = None,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        cwd = _resolve_repo_path(repo_path)
        args: list[str] = ["diff", "--no-color"]
        if staged:
            args.append("--staged")
        if commit:
            args.append(commit)
        if target:
            args.extend(["--", target])

        try:
            stdout, stderr, rc = await _git(*args, cwd=cwd)
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git diff timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)

        return ToolResult(
            tool_name=self.name,
            success=True,
            output=_truncate(stdout.strip()) or "(no changes)",
            metadata={"repo_path": cwd, "staged": staged},
        )

    def summarize_call(self, **kwargs) -> str:
        staged = " --staged" if kwargs.get("staged") else ""
        return f"git_diff(){staged}"


# ---------------------------------------------------------------------------
# GitLog
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class GitLog(_RepoScopedTool):
    """Show the commit history."""

    name = "git_log"
    description = (
        "Show commit history. "
        "Use ``max_count`` to limit the number of entries (default: 20). "
        "Use ``oneline`` for compact output. "
        "Use ``path`` to filter commits touching a specific file/directory."
    )
    parameters = {
        "type": "object",
        "properties": {
            "repo_path": {
                "type": "string",
                "description": "Optional path to the git repository.",
            },
            "max_count": {
                "type": "integer",
                "description": "Maximum number of commits to show (default: 20).",  # noqa: E501
                "default": 20,
            },
            "oneline": {
                "type": "boolean",
                "description": "Use compact one-line-per-commit format.",
                "default": False,
            },
            "path": {
                "type": "string",
                "description": "Optional file/directory to filter commits by.",
            },
        },
    }

    permission = Permission(ActionType.READ, RiskLevel.SAFE)

    #: A git read touches nothing; the loop may continue while it runs.
    backgroundable = True

    async def execute(
        self,
        repo_path: str | None = None,
        max_count: int = 20,
        oneline: bool = False,
        path: str | None = None,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        cwd = _resolve_repo_path(repo_path)
        args: list[str] = ["log", f"-n{max_count}", "--no-color"]
        if oneline:
            args.append("--oneline")
        else:
            args.append("--format=%h %ad %an: %s")
            args.append("--date=short")
        if path:
            args.extend(["--", path])

        try:
            stdout, stderr, rc = await _git(*args, cwd=cwd)
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git log timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)

        return ToolResult(
            tool_name=self.name,
            success=True,
            output=_truncate(stdout.strip()) or "(no commits)",
            metadata={"repo_path": cwd, "max_count": max_count},
        )

    def summarize_call(self, **kwargs) -> str:
        n = kwargs.get("max_count", 20)
        return f"git_log(n={n})"


# ---------------------------------------------------------------------------
# GitCommit
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class GitCommit(_RepoScopedTool):
    """Create a new commit with staged changes."""

    name = "git_commit"
    description = (
        "Create a new commit with all currently staged changes. "
        "Use ``message`` for the commit message. "
        "If nothing is staged the tool will fail — use ``git add`` via the "
        "shell tool first."
    )
    parameters = {
        "type": "object",
        "properties": {
            "repo_path": {
                "type": "string",
                "description": "Optional path to the git repository.",
            },
            "message": {
                "type": "string",
                "description": "The commit message.",
            },
        },
        "required": ["message"],
    }

    permission = Permission(ActionType.WRITE, RiskLevel.MUTATING)

    async def execute(
        self,
        message: str,
        repo_path: str | None = None,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        cwd = _resolve_repo_path(repo_path)
        try:
            stdout, stderr, rc = await _git(
                "commit", "-m", message, cwd=cwd, timeout=60
            )
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git commit timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)

        return ToolResult(
            tool_name=self.name,
            success=True,
            output=_truncate(stdout.strip()),
            metadata={"repo_path": cwd, "message": message},
        )

    def summarize_call(self, **kwargs) -> str:
        msg = kwargs.get("message", "?")
        short = msg[:50] + "..." if len(msg) > 50 else msg
        return f"git_commit({short!r})"


# ---------------------------------------------------------------------------
# GitBranch
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class GitBranch(_RepoScopedTool):
    """List, create, or delete branches."""

    name = "git_branch"
    description = (
        "List, create, or delete git branches. "
        "With no arguments, lists local branches. "
        "Use ``name`` to create a new branch. "
        "Use ``delete`` to delete a branch. "
        "Use ``remote`` to show remote-tracking branches."
    )
    parameters = {
        "type": "object",
        "properties": {
            "repo_path": {
                "type": "string",
                "description": "Optional path to the git repository.",
            },
            "name": {
                "type": "string",
                "description": "Name of the branch to create.",
            },
            "delete": {
                "type": "string",
                "description": "Name of the branch to delete.",
            },
            "remote": {
                "type": "boolean",
                "description": "List remote-tracking branches (``-r``).",
                "default": False,
            },
        },
    }

    # Dynamic: listing is a safe read; creating/deleting is a mutating write
    permission = Permission(ActionType.READ, RiskLevel.SAFE)

    def analyze_call(self, **kwargs) -> CallAnalysis:
        permission = self.permission
        if kwargs.get("name") or kwargs.get("delete"):
            permission = Permission(ActionType.WRITE, RiskLevel.MUTATING)
        repo = {"repo_path": kwargs.get("repo_path") or Path.cwd()}
        return CallAnalysis(
            permission=permission,
            reach=self._reach_for_permission(permission, repo),
        )

    async def execute(
        self,
        repo_path: str | None = None,
        name: str | None = None,
        delete: str | None = None,
        remote: bool = False,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        cwd = _resolve_repo_path(repo_path)

        if delete:
            return await self._delete_branch(cwd, delete)
        if name:
            return await self._create_branch(cwd, name)

        # List branches
        args = ["branch", "--no-color"]
        if remote:
            args.append("-r")

        try:
            stdout, stderr, rc = await _git(*args, cwd=cwd)
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git branch timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)

        return ToolResult(
            tool_name=self.name,
            success=True,
            output=_truncate(stdout.strip()) or "(no branches)",
            metadata={"repo_path": cwd, "remote": remote},
        )

    async def _create_branch(self, cwd: str, name: str) -> ToolResult:
        try:
            stdout, stderr, rc = await _git("branch", name, cwd=cwd)
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git branch timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"Created branch '{name}'.",
            metadata={"repo_path": cwd, "branch": name},
        )

    async def _delete_branch(self, cwd: str, name: str) -> ToolResult:
        try:
            stdout, stderr, rc = await _git("branch", "-d", name, cwd=cwd)
        except TimeoutError:
            return ToolResult(
                tool_name=self.name, success=False, output="",
                error="git branch timed out.",
            )
        if rc != 0:
            return _git_error(self.name, stderr, rc)
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=_truncate(stdout.strip()) or f"Deleted branch '{name}'.",
            metadata={"repo_path": cwd, "branch": name},
        )

    def summarize_call(self, **kwargs) -> str:
        if kwargs.get("delete"):
            return f"git_branch(delete={kwargs['delete']!r})"
        if kwargs.get("name"):
            return f"git_branch(create={kwargs['name']!r})"
        return "git_branch(list)"

"""Shell tool — run shell commands with timeout and classification."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
from pathlib import Path
from typing import TYPE_CHECKING

from toddler.tools.base import BaseTool, ToolResult
from toddler.tools.builtin._names import EXPANSION_MARK
from toddler.tools.builtin.shell.analysis import (
    ShellAnalysis,
    analyze_shell_command,
    classify_command,
)
from toddler.tools.policy import ActionType, Permission, RiskLevel
from toddler.tools.registry import TOOL_CATALOG
from toddler.tools.utils import display_path

if TYPE_CHECKING:
    from toddler.agent.state import AgentState

__all__ = ["Shell"]


def _working_dir(working_dir: str | None) -> Path:
    """Where the command runs — ``working_dir``, or the process cwd.

    Named as the caller wrote it, since that is what a message about it
    should say; running in it is the same directory either way, links and
    all.
    """
    return display_path(working_dir) if working_dir else Path.cwd()


def _dynamic_path(raw: str) -> Path:
    """A dynamic token as a permission path.

    The policy reads ``EXPANSION_MARK`` as an unknown reach and asks.  A
    token without the marker (a backtick substitution, process
    substitution, or brace expression) gets the marker so it is still
    treated as unknown rather than as a local relative path.
    """
    if EXPANSION_MARK in raw:
        return Path(raw)
    return Path(EXPANSION_MARK + raw)


def _permission_paths(analysis: ShellAnalysis) -> list[Path]:
    """Paths for the permission gate, with cwd fallback when incomplete."""
    if analysis.complete:
        return list(analysis.paths)
    cwd = analysis.cwd
    paths: list[Path] = [cwd] if cwd is not None else []
    paths.extend(analysis.paths)
    paths.extend(_dynamic_path(raw) for raw in analysis.unresolved)
    return list(dict.fromkeys(paths))


def _lock_paths(analysis: ShellAnalysis) -> list[Path] | None:
    """Paths for the mutation lock table.

    ``[]`` means no lock; ``None`` means unknown reach (exclusive).
    """
    if not analysis.mutating:
        return []
    if analysis.unresolved:
        return None
    if analysis.complete:
        return list(analysis.paths)
    cwd = analysis.cwd
    paths: list[Path] = [cwd] if cwd is not None else []
    paths.extend(analysis.paths)
    return list(dict.fromkeys(paths))


@TOOL_CATALOG.register()
class Shell(BaseTool):
    """Execute a shell command with timeout and working-directory support.

    Commands are **classified** before execution — the action is always
    ``EXECUTE`` and the risk is one of:
    - ``SAFE`` — read-only / introspection commands (auto-approved)
    - ``MUTATING`` — bounded writes (confirm by default, auto in AUTO)
    - ``DANGEROUS`` — everything else (always requires confirmation)
    - ``FORBIDDEN`` — backgrounding and detaching constructs, refused
      outright with no approval prompt

    Output is truncated to a configurable maximum length to prevent
    flooding the context window.
    """

    name = "shell"
    description = (
        "Execute a shell command. "
        "Use ``command`` for the shell command to run. "
        "Set ``working_dir`` to change the working directory. "
        "Set ``timeout`` to override the default timeout in seconds. "
        "Output is truncated to avoid flooding the context window."
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The shell command to execute.",
            },
            "working_dir": {
                "type": "string",
                "description": (
                    "Optional working directory. Defaults to the current "
                    "working directory."
                ),
            },
            "timeout": {
                "type": "integer",
                "description": (
                    "Optional timeout in seconds. Defaults to 60."
                ),
            },
        },
        "required": ["command"],
    }

    def __init__(
        self,
        default_timeout: int = 60,
        max_output: int = 50_000,
    ) -> None:
        self._default_timeout = default_timeout
        self._max_output = max_output

    # ------------------------------------------------------------------
    # Permission (dynamic — based on the command string)
    # ------------------------------------------------------------------

    #: Static fallback: a safe execute (classification is done per-call).
    permission = Permission(ActionType.EXECUTE, RiskLevel.SAFE)

    #: A running command may be detached; the loop collects its result
    #: before the next request.
    backgroundable = True

    def get_permission(self, **kwargs) -> Permission:
        command = str(kwargs.get("command", ""))
        if not command:
            return Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)
        return classify_command(command)

    def forbidden_reason(self, **kwargs) -> str | None:
        """Why a command is refused outright — e.g. backgrounding."""
        analysis = self._analyze(kwargs)
        if analysis.forbidden is None:
            return None
        return (
            f"{analysis.forbidden}; background commands are not allowed — "
            "run the command in the foreground"
        )

    # ------------------------------------------------------------------
    # File scope (dynamic — based on the command string)
    # ------------------------------------------------------------------

    def _analyze(self, kwargs: dict) -> ShellAnalysis:
        cwd = _working_dir(kwargs.get("working_dir"))
        return analyze_shell_command(str(kwargs.get("command", "")), cwd)

    def get_scope_paths(self, **kwargs) -> list[Path]:
        """The paths the permission gate should place.

        A complete analysis returns the canonical paths the command touches;
        an incomplete one adds the resolved cwd as a fallback guard and keeps
        unresolved expansions as external markers.
        """
        return _permission_paths(self._analyze(kwargs))

    def get_lock_paths(self, **kwargs) -> list[Path] | None:
        """The paths a mutating call reserves.

        Complete mutating analysis locks only its concrete canonical paths.
        Incomplete mutation adds the resolved cwd; unresolved/dynamic reach
        returns ``None`` for exclusive locking.  Non-mutating calls return
        an empty list.
        """
        return _lock_paths(self._analyze(kwargs))

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def execute(
        self,
        command: str,
        working_dir: str | None = None,
        timeout: int | None = None,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        cwd = str(_working_dir(working_dir))
        if working_dir and not Path(cwd).is_dir():
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Working directory does not exist: {cwd}",
            )

        reason = self.forbidden_reason(command=command, working_dir=working_dir)  # noqa: E501
        if reason is not None:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=(
                    f"Blocked: {self.summarize_call(command=command)} — "
                    f"{reason}. The call was not executed."
                ),
            )

        effective_timeout = (
            timeout if timeout is not None else self._default_timeout
        )

        try:
            stdout, stderr, returncode = await _run_command(
                command,
                cwd=cwd,
                timeout=effective_timeout,
            )
        except TimeoutError:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Command timed out after {effective_timeout}s: "
                      f"{command[:200]}",
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Failed to execute command: {exc}",
            )

        # Build output
        parts: list[str] = []
        if stdout:
            parts.append(stdout)
        if stderr:
            parts.append(f"[stderr]\n{stderr}")
        output = "\n".join(parts).strip()

        # Truncate
        if len(output) > self._max_output:
            output = (
                output[: self._max_output]
                + f"\n\n... (truncated {len(output) - self._max_output} chars)"
            )

        success = returncode == 0
        return ToolResult(
            tool_name=self.name,
            success=success,
            output=output or "(no output)",
            metadata={
                "command": command,
                "returncode": returncode,
                "cwd": cwd,
                "timeout": effective_timeout,
            },
        )

    def summarize_call(self, **kwargs) -> str:
        cmd = kwargs.get("command", "?")
        short = cmd[:60] + "..." if len(cmd) > 60 else cmd
        return f"shell({short!r})"

    def _prompt_title(self, **kwargs) -> str:  # noqa: ARG002
        """A command is a command, and the card asks about running it."""
        return "Allow this bash command?"

    def _prompt_content(self, **kwargs) -> str | None:
        """The gate card's content block is the command itself.

        The classifier's whole verdict is about this string, so it is what
        the user has to read before answering — the model's one-line
        description cannot stand in for it.  Verbatim and untruncated: the
        browser caps and scrolls the block, the terminal collapses it to a
        single line on its own.
        """
        command = kwargs.get("command")
        if isinstance(command, str) and command.strip():
            return command
        return None


# ---------------------------------------------------------------------------
# Internal — asyncio subprocess runner
# ---------------------------------------------------------------------------


async def _run_command(
    command: str,
    cwd: str | None = None,
    timeout: int = 60,
) -> tuple[str, str, int]:
    """Run a shell command and return ``(stdout, stderr, returncode)``.

    Uses ``asyncio.create_subprocess_shell`` for non-blocking I/O.  The
    shell leads its own session (``start_new_session``) so the whole
    process tree shares one process group: a timeout or cancellation
    kills the group, and anything still in it after the shell exits is
    swept, so no descendant outlives the call.
    """
    proc = await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        # Inherit a clean environment from the current process
        env={**os.environ},
        start_new_session=True,
    )

    def kill_group() -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
    except TimeoutError:
        kill_group()
        await proc.wait()
        raise
    except asyncio.CancelledError:
        kill_group()
        await proc.wait()
        raise
    kill_group()

    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")
    return stdout, stderr, proc.returncode or 0

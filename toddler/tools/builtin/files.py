"""File-system tools — ReadFile, WriteFile, EditFile."""

from __future__ import annotations

import os
import secrets
import stat
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from toddler.tools.base import BaseTool, CallAnalysis, ToolResult
from toddler.tools.policy import ActionType, Permission, RiskLevel
from toddler.tools.registry import TOOL_CATALOG
from toddler.tools.utils import display_path, expand_path

if TYPE_CHECKING:
    from toddler.agent.state import AgentState


def _open_temp(path: Path) -> tuple[int, Path]:
    """Create a unique temp file beside *path*, on the same filesystem."""
    while True:
        candidate = path.parent / f".toddler-{secrets.token_hex(8)}.tmp"
        try:
            fd = os.open(
                candidate,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o666,
            )
        except FileExistsError:
            continue
        return fd, candidate


def _atomic_write_text(path: Path, text: str) -> None:
    """Replace *path* atomically with *text*.

    Writes to a same-directory temp file, syncs it, preserves the existing
    mode, then replaces the target with ``os.replace``.  On any failure the
    temp file is removed and the original stays untouched.
    """
    try:
        mode: int | None = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = None
    else:
        if not os.access(path, os.W_OK):
            raise PermissionError(f"Permission denied: {path}")

    fd, tmp_path = _open_temp(path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        if fd != -1:
            with suppress(OSError):
                os.close(fd)
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise

# ---------------------------------------------------------------------------
# ReadFile
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class ReadFile(BaseTool):
    """Read a file from the local filesystem and return its contents.

    Supports optional ``offset`` and ``limit`` for reading long files.
    """

    name = "read_file"
    description = (
        "Read a file from disk. "
        "Use ``offset`` and ``limit`` (especially handy for long files), "
        "but it's recommended to read the whole file by not providing these "
        "parameters."
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Absolute path to the file to read.",
            },
            "offset": {
                "type": "integer",
                "description": "Line number to start reading from (1-indexed).",  # noqa: E501
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of lines to read.",
            },
        },
        "required": ["file_path"],
    }

    #: The file it names is what the call does — no call-description param.
    require_description_parameter = False

    #: The file it reads is the whole of its reach — the gate places it.
    path_params = ("file_path",)

    permission = Permission(ActionType.READ, RiskLevel.SAFE)

    #: A read touches nothing; the loop may continue while it runs.
    backgroundable = True

    async def execute(
        self,
        file_path: str,
        offset: int | None = None,
        limit: int | None = None,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        path = Path(file_path).expanduser().resolve()
        # What the file is called to whoever asked for it: the resolved
        # path is what gets opened, and on macOS it can be spelled quite
        # differently (``/tmp`` is ``/private/tmp``).
        named = display_path(file_path)
        if not path.exists():
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"File not found: {named}",
            )
        if path.is_dir():
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Path is a directory, not a file: {named}",
            )

        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Cannot read {named} — not a UTF-8 text file.",
            )

        lines = text.splitlines(keepends=True)

        # Apply offset / limit slicing
        start = (offset - 1) if offset is not None else 0
        end = start + limit if limit is not None else len(lines)

        sliced = lines[start:end]

        # Build output with line numbers
        newline = "\n"
        out_lines: list[str] = []
        for i, line in enumerate(sliced, start=start + 1):
            out_lines.append(f"{i}\t{line.rstrip(newline)}")

        output = "\n".join(out_lines)
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=output,
            metadata={"path": str(path), "total_lines": len(lines)},
        )

    def summarize_call(self, **kwargs) -> str:
        path = kwargs.get("file_path", "?")
        return f"read_file({Path(path).name})"

    def _prompt_title(self, **kwargs) -> str:  # noqa: ARG002
        """The call is about a file, so the card asks about that."""
        return "Allow read this file?"


# ---------------------------------------------------------------------------
# WriteFile
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class WriteFile(BaseTool):
    """Write (create or overwrite) a file on disk.

    Creates parent directories if they don't exist.  Creating a new file
    is classified ``SAFE`` — it replaces nothing — while overwriting an
    existing one is ``MUTATING``.
    """

    name = "write_file"
    description = (
        "Write a file to the local filesystem. "
        "Creates parent directories automatically. "
        "Overwrites the existing file if there is one at the provided path."
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Absolute path to the file to write.",
            },
            "content": {
                "type": "string",
                "description": "The content to write to the file.",
            },
        },
        "required": ["file_path", "content"],
    }

    #: The file it names is what the call does — no call-description param.
    require_description_parameter = False

    #: The file it writes is the whole of its reach — the gate places it.
    path_params = ("file_path",)

    #: Static fallback: an existing target is a mutating overwrite.  A
    #: new target is classified safe per call in :meth:`analyze_call`.
    permission = Permission(ActionType.WRITE, RiskLevel.MUTATING)

    def analyze_call(self, **kwargs) -> CallAnalysis:
        """Creating a new file is safe; overwriting one is not.

        A target already on disk — including a dangling symlink — is a
        mutating overwrite; a new target is a safe write.  Either way
        the reach writes the target.  An unusable path keeps the static
        mutating fallback so the call asks rather than slipping through.
        """
        path = expand_path(kwargs.get("file_path"))
        permission = self.permission
        if path is not None and not os.path.lexists(path):
            permission = Permission(ActionType.WRITE, RiskLevel.SAFE)
        return CallAnalysis(
            permission=permission,
            reach=self._reach_for_permission(permission, kwargs),
        )

    async def execute(
        self,
        file_path: str,
        content: str,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        path = Path(file_path).expanduser().resolve()
        named = display_path(file_path)

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, content)
        except OSError as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Failed to write {named}: {exc}",
            )

        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"Wrote {len(content)} bytes to {named}.",
            metadata={"path": str(path), "bytes": len(content)},
        )

    def summarize_call(self, **kwargs) -> str:
        path = kwargs.get("file_path", "?")
        return f"write_file({Path(path).name})"

    def _prompt_title(self, **kwargs) -> str:  # noqa: ARG002
        """The call is about a file, so the card asks about that."""
        return "Allow write this file?"


# ---------------------------------------------------------------------------
# EditFile
# ---------------------------------------------------------------------------


@TOOL_CATALOG.register()
class EditFile(BaseTool):
    """Perform exact string replacement in an existing file.

    Validates that ``old_string`` appears **exactly once** — the edit is
    rejected with a clear error message otherwise.  This constraint prevents
    ambiguous edits and encourages the LLM to provide enough context for a
    unique match.
    """

    name = "edit_file"
    description = (
        "Performs exact string replacement in a file. "
        "``old_string`` must match the file exactly, including whitespace "
        "and indentation, and must appear exactly once in the file — "
        "the edit fails otherwise. "
        "Set ``replace_all`` to ``true`` to replace every occurrence."
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Absolute path to the file to modify.",
            },
            "old_string": {
                "type": "string",
                "description": "The text to replace.",
            },
            "new_string": {
                "type": "string",
                "description": "The replacement text.",
            },
            "replace_all": {
                "type": "boolean",
                "description": (
                    "Replace all occurrences of old_string (default: false)."
                ),
                "default": False,
            },
        },
        "required": ["file_path", "old_string", "new_string"],
    }

    #: The file it names is what the call does — no call-description param.
    require_description_parameter = False

    #: The file it rewrites is the whole of its reach — the gate places it.
    path_params = ("file_path",)

    permission = Permission(ActionType.WRITE, RiskLevel.MUTATING)

    async def execute(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        path = Path(file_path).expanduser().resolve()
        named = display_path(file_path)

        if not path.exists():
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"File not found: {named}",
            )
        if path.is_dir():
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Path is a directory, not a file: {named}",
            )

        try:
            original = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Cannot edit {named} — not a UTF-8 text file.",
            )

        count = original.count(old_string)

        if count == 0:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=(
                    f"old_string not found in {named}. "
                    "The text to replace must match exactly, including "
                    "whitespace and indentation."
                ),
            )

        if not replace_all and count > 1:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=(
                    f"old_string appears {count} times in {named}. "
                    "Add more context to make it unique, or set "
                    "``replace_all=true`` to replace every occurrence."
                ),
            )

        modified = original.replace(old_string, new_string)
        # Where the replacement starts, in the file as this call read it.
        # The web card uses it to reveal the exact occurrence after the edit:
        # new_string may already occur elsewhere, and a text search would
        # land on the wrong one.  Line is 1-based, column 0-based.
        offset = original.find(old_string)
        line_start = original.count("\n", 0, offset) + 1
        column_start = offset - (original.rfind("\n", 0, offset) + 1)

        try:
            _atomic_write_text(path, modified)
        except OSError as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                output="",
                error=f"Failed to write {named}: {exc}",
            )

        replaced = count if replace_all else 1
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"Replaced {replaced} occurrence(s) in {named}.",
            metadata={
                "path": str(path),
                "occurrences_replaced": replaced,
                "replace_all": replace_all,
                "line_start": line_start,
                "column_start": column_start,
            },
        )

    def summarize_call(self, **kwargs) -> str:
        path = kwargs.get("file_path", "?")
        return f"edit_file({Path(path).name})"

    def _prompt_title(self, **kwargs) -> str:  # noqa: ARG002
        """The call is about a file, so the card asks about that."""
        return "Allow edit this file?"

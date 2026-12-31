"""Shell command classification — every command in it, or nothing.

:func:`~toddler.tools.builtin.shell.classify_command` decides whether a command
is auto-approved or needs confirmation.  The rule under test is that a
safe prefix must not launder what follows it: a command is safe only when
every command it runs is, however they are joined.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from toddler.tools.builtin.shell import Shell, classify_command
from toddler.tools.builtin.shell.tool import _run_command
from toddler.tools.policy import (
    ActionType,
    Decision,
    FileScope,
    Permission,
    PermissionManager,
    PermissionMode,
    RiskLevel,
)

# ---------------------------------------------------------------------------
# Chaining
# ---------------------------------------------------------------------------


class TestSegmentChaining:
    """One unsafe command is enough, at any position and any joiner."""

    @pytest.mark.parametrize(
        "command",
        [
            "ls && python exploit.py",
            "ls | python exploit.py",
            "ls; python exploit.py",
            "ls\npython exploit.py",
            "ls && git commit -m x",
            "git status\ngit commit -m x",
        ],
    )
    def test_a_safe_prefix_does_not_launder_the_rest(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)

    @pytest.mark.parametrize(
        "command",
        [
            "ls && echo hi",
            "ls | wc -l",
            "echo one\necho two",
            "find . -name '*.py' -type f | wc -l",
        ],
    )
    def test_all_segments_safe_is_safe(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.SAFE)

    def test_a_separator_inside_quotes_is_not_a_boundary(self):
        """Quoting is what keeps this one command."""
        assert classify_command('echo "a; b"') == Permission(ActionType.EXECUTE, RiskLevel.SAFE)


# ---------------------------------------------------------------------------
# Single commands
# ---------------------------------------------------------------------------


class TestKnownShapes:
    """The one-command cases the classifier already knew.

    A segment carries more than the first token now, so these pin the
    verdicts that must not move with it.
    """

    @pytest.mark.parametrize(
        "command",
        [
            "ls -la",
            "echo hi 2>&1",
            "git status",
            "git log -n5 --oneline",
            "git branch -a",
            "python -V",
            "node --version",
        ],
    )
    def test_safe(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.SAFE)

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf /tmp/x",
            "sudo ls",
            "git push",
            "git branch -D feature",
            "git checkout -b new",
            "python x.py",
            "python -c 'print(1)'",
            "node script.js",
        ],
    )
    def test_dangerous(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)

    @pytest.mark.parametrize(
        "command",
        ["git -C /tmp push", "git --git-dir=/tmp/r commit -m x"],
    )
    def test_a_flag_does_not_hide_the_subcommand(self, command):
        """Scanning every argument rather than the subcommand slot."""
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


# ---------------------------------------------------------------------------
# What the classifier refuses to reason about
# ---------------------------------------------------------------------------


class TestInvisibleNesting:
    """A substitution hides a nested command — confirm instead."""

    @pytest.mark.parametrize(
        "command", ["echo $(ls)", "echo `ls`", 'echo "$(python x)"'],
    )
    def test_dangerous(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


class TestUnparseable:
    """Uncertain is dangerous, including "this is not even a command"."""

    @pytest.mark.parametrize("command", ["", "   ", 'echo "unbalanced'])
    def test_dangerous(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


class TestMutatingCommands:
    """Recognized writes need confirmation in MANUAL but are not dangerous."""

    @pytest.mark.parametrize(
        "command",
        [
            "cat file.txt > out.txt",
            "echo hi > out.txt",
            "touch newfile",
            "mkdir newdir",
            "sed -i 's/a/b/' file.txt",
        ],
    )
    def test_mutating(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)


# ---------------------------------------------------------------------------
# The tool
# ---------------------------------------------------------------------------


class TestShellTool:
    """The tool asks the classifier per call, and runs whole scripts."""

    def test_permission_comes_from_the_command(self):
        tool = Shell()
        assert tool.analyze_call(command="ls -la").permission == Permission(
            ActionType.EXECUTE, RiskLevel.SAFE,
        )
        assert tool.analyze_call(
            command="ls && rm -rf /tmp/x",
        ).permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)

    async def test_a_multi_line_command_runs_every_line(self):
        """Newlines are a script, not a rejection: the whole string goes
        to the shell, which is why classification has to read it all."""
        result = await Shell().execute(command="echo one\necho two")

        assert result.success
        assert result.output == "one\ntwo"

    async def test_a_forbidden_command_is_refused_without_spawning(
        self, tmp_path,
    ):
        marker = tmp_path / "marker"
        result = await Shell().execute(
            command=f"touch {marker} &", working_dir=str(tmp_path),
        )

        assert not result.success
        assert "Blocked" in result.error
        assert "background" in result.error
        assert not marker.exists()


# ---------------------------------------------------------------------------
# Forbidden risk — backgrounding and detaching constructs
# ---------------------------------------------------------------------------


class TestForbiddenCommands:
    """Commands that outlive or escape the foreground shell are banned."""

    @pytest.mark.parametrize(
        "command",
        [
            "ls &",
            "sleep 5 &",
            "ls && rm x &",
            "sleep 5 | cat &",
            "nohup sleep 5",
            "setsid sleep 5",
            "/usr/bin/nohup sleep 5",
            "disown -a",
            "bg",
            "coproc sleep 5",
            "(sleep 5 &)",
            "{ sleep 5 & }",
            "if true; then sleep 5 & fi",
            "echo $(sleep 5 &)",
            "echo $(nohup sleep 5)",
            "echo `nohup sleep 5`",
            "echo $(cat $(nohup sleep 5))",
            "cat <(nohup sleep 5)",
            "x=$(nohup sleep 5)",
            "echo x > $(nohup sleep 5)",
        ],
    )
    def test_forbidden(self, command):
        assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN)

    @pytest.mark.parametrize(
        "command",
        [
            "echo hi 2>&1",
            "echo hi &>/dev/null",
            'echo "a & b"',
        ],
    )
    def test_redirections_and_quoted_ampersands_are_not_backgrounding(
        self, command,
    ):
        assert classify_command(command) != Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN)

    def test_reason_names_the_banned_construct(self):
        tool = Shell()
        assert "nohup" in tool.forbidden_reason(command="nohup sleep 5")
        assert "background" in tool.forbidden_reason(command="sleep 5 &")
        assert tool.forbidden_reason(command="ls -la") is None

    @pytest.mark.parametrize("mode", list(PermissionMode))
    @pytest.mark.parametrize("scope", list(FileScope))
    def test_denied_in_every_mode_and_scope(self, mode, scope):
        decision = PermissionManager().decide(
            Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN), scope, mode,
        )
        assert decision is Decision.DENY

    def test_blocked_message_names_the_banned_construct(self):
        tool = Shell()
        params = {"command": "sleep 5 &"}
        message = PermissionManager().blocked_message(
            tool,
            params,
            permission=Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
            analysis=tool.analyze_call(**params),
        )

        assert "Blocked" in message
        assert "background" in message
        assert "cannot be approved" in message


# ---------------------------------------------------------------------------
# Process group cleanup
# ---------------------------------------------------------------------------


async def _wait_gone(pid: int, timeout: float = 2.0) -> bool:
    """Whether *pid* exits within *timeout* seconds (a zombie counts as gone)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        await asyncio.sleep(0.02)
    return False


async def _wait_for_file(path, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if path.exists():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"{path} was never written")


class TestProcessGroupCleanup:
    """The command runs in its own session; timeout/cancel kills the group."""

    async def test_timeout_kills_the_whole_process_group(self, tmp_path):
        pidfile = tmp_path / "pid"
        command = f"sleep 30 & echo $! > {pidfile}; wait"

        with pytest.raises(TimeoutError):
            await _run_command(command, timeout=0.5)

        pid = int(pidfile.read_text().strip())
        assert await _wait_gone(pid)

    async def test_cancellation_kills_the_whole_process_group(self, tmp_path):
        pidfile = tmp_path / "pid"
        command = f"sleep 30 & echo $! > {pidfile}; wait"
        task = asyncio.create_task(_run_command(command, timeout=30))
        await _wait_for_file(pidfile)
        pid = int(pidfile.read_text().strip())

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert await _wait_gone(pid)

    async def test_straggler_is_swept_after_normal_completion(self, tmp_path):
        pidfile = tmp_path / "pid"
        command = f"sleep 30 >/dev/null 2>&1 & echo $! > {pidfile}"

        _, _, returncode = await _run_command(command, timeout=5)

        assert returncode == 0
        pid = int(pidfile.read_text().strip())
        assert await _wait_gone(pid)

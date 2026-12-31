"""Shell command analysis — AST parsing, resolved paths, completeness."""

from __future__ import annotations

from pathlib import Path

import pytest

from toddler.agent.state import AgentState
from toddler.tools.base import ToolCall
from toddler.tools.builtin.shell import (
    Shell,
    analyze_shell_command,
    classify_command,
)
from toddler.tools.locks import resolve_lock_request
from toddler.tools.manager import DirectCall, ToolManager
from toddler.tools.policy import (
    ActionType,
    Decision,
    FileScope,
    FileScopePolicy,
    Permission,
    PermissionManager,
    PermissionMode,
    RiskLevel,
)
from toddler.tools.registry import ToolRegistry


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "ws"
    path.mkdir()
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    (path / "b.txt").write_text("b\n", encoding="utf-8")
    (path / "sub").mkdir()
    (path / "sub" / "nested.txt").write_text("n\n", encoding="utf-8")
    return path


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    path = tmp_path / "outside"
    path.mkdir()
    return path


def _scope(command: str, cwd: Path, workspace: Path) -> FileScope:
    analysis = Shell().analyze_call(
        command=command, working_dir=str(cwd),
    )
    policy = FileScopePolicy(workspace)
    return PermissionManager(policy).classify_reach(analysis.reach)


# ---------------------------------------------------------------------------
# Resolution and completeness
# ---------------------------------------------------------------------------


def test_touch_resolves_nonexistent_target_against_cwd(outside):
    analysis = analyze_shell_command("touch newfile", outside)

    assert analysis.permission == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)
    assert analysis.mutating is True
    assert analysis.complete is True
    assert analysis.paths == ((outside / "newfile").resolve(),)
    assert analysis.unresolved == ()
    assert analysis.cwd == outside.resolve()


def test_relative_dotdot_and_symlink_paths_are_canonical(workspace):
    link = workspace / "link.txt"
    link.symlink_to(workspace / "a.txt")

    analysis = analyze_shell_command(
        "touch ./sub/../a.txt link.txt", workspace,
    )

    assert analysis.complete is True
    assert analysis.paths == (
        (workspace / "a.txt").resolve(),
    )
    request = resolve_lock_request(analysis.permission, analysis.reach)
    assert request.writes == analysis.paths
    assert request.reads == ()


def test_complete_absolute_path_ignores_external_cwd(workspace, outside):
    target = workspace / "file.txt"
    command = f"rm {target}"

    analysis = analyze_shell_command(command, outside)
    assert analysis.complete is True
    assert analysis.paths == (target.resolve(),)

    call = Shell().analyze_call(
        command=command, working_dir=str(outside),
    )
    assert call.reach.write == (target.resolve(),)
    assert _scope(command, outside, workspace) is FileScope.WORKSPACE


def test_incomplete_command_adds_cwd_guard(workspace, outside):
    script = workspace / "script.py"
    command = f"python {script}"

    analysis = analyze_shell_command(command, outside)
    assert analysis.complete is False
    assert analysis.mutating is True
    assert script.resolve() in analysis.paths

    scope_paths = FileScopePolicy(workspace).scope_paths(analysis.reach)
    assert outside.resolve() in scope_paths
    assert script.resolve() in scope_paths
    assert _scope(command, outside, workspace) is FileScope.EXTERNAL


def test_relative_path_with_external_cwd_is_external(workspace, outside):
    command = "rm a.txt"

    assert _scope(command, outside, workspace) is FileScope.EXTERNAL


def test_default_cwd_commands_surface_cwd(workspace, outside):
    analysis = analyze_shell_command("ls", outside)
    assert analysis.complete is True
    assert analysis.paths == (outside.resolve(),)
    assert _scope("ls", outside, workspace) is FileScope.EXTERNAL

    find = analyze_shell_command(
        "find . -name '*.py' -type f", workspace,
    )
    assert find.complete is True
    assert find.paths == (workspace.resolve(),)


def test_glob_in_complete_command_is_incomplete(workspace):
    command = "rm *.txt"
    analysis = analyze_shell_command(command, workspace)

    assert analysis.complete is False
    assert analysis.mutating is True
    call = Shell().analyze_call(
        command=command, working_dir=str(workspace),
    )
    request = resolve_lock_request(call.permission, call.reach)
    assert workspace.resolve() in request.writes
    assert (workspace / "a.txt").resolve() in analysis.paths
    assert (workspace / "b.txt").resolve() in analysis.paths


def test_dynamic_expansion_is_incomplete_and_marks_external(workspace):
    command = "touch $FILE"
    analysis = analyze_shell_command(command, workspace)

    assert analysis.complete is False
    assert analysis.mutating is True
    assert analysis.unresolved == ("$FILE",)
    call = Shell().analyze_call(
        command=command, working_dir=str(workspace),
    )
    request = resolve_lock_request(call.permission, call.reach)
    assert request.exclusive is True

    assert _scope("cat $HOME/.env", workspace, workspace) is FileScope.EXTERNAL


def test_literal_assignment_substitutes_in_simple_expansion(workspace):
    plain = analyze_shell_command("FILE=file.txt; cat $FILE", workspace)
    assert plain.complete is False
    assert plain.unresolved == ()
    assert (workspace / "file.txt").resolve() in plain.paths

    quoted = analyze_shell_command('FILE=file.txt; cat "$FILE"', workspace)
    assert (workspace / "file.txt").resolve() in quoted.paths

    braced = analyze_shell_command("FILE=file.txt; cat ${FILE}", workspace)
    assert (workspace / "file.txt").resolve() in braced.paths

    redirect = analyze_shell_command(
        "FILE=out.txt; echo hi > $FILE", workspace,
    )
    assert redirect.mutating is True
    assert (workspace / "out.txt").resolve() in redirect.paths


def test_assignment_chains_and_reassignment(workspace):
    chained = analyze_shell_command("A=a.txt; B=$A; cat $B", workspace)
    assert (workspace / "a.txt").resolve() in chained.paths

    reassigned = analyze_shell_command(
        "F=a.txt; F=b.txt; cat $F", workspace,
    )
    assert (workspace / "b.txt").resolve() in reassigned.paths
    assert (workspace / "a.txt").resolve() not in reassigned.paths


def test_prefix_assignment_is_not_substituted(workspace):
    """A prefix assignment applies after argument expansion."""
    analysis = analyze_shell_command(
        "FILE=file.txt cat $FILE", workspace,
    )
    assert analysis.unresolved == ("$FILE",)
    assert (workspace / "file.txt").resolve() not in analysis.paths


def test_assignment_scope_is_respected(workspace):
    conditional = analyze_shell_command(
        "F=a.txt; if true; then F=b.txt; fi; cat $F", workspace,
    )
    assert conditional.unresolved == ("$F",)
    assert (workspace / "b.txt").resolve() not in conditional.paths

    subshell = analyze_shell_command(
        "F=a.txt; echo $(F=b.txt; cat $F); cat $F", workspace,
    )
    assert (workspace / "a.txt").resolve() in subshell.paths
    assert (workspace / "b.txt").resolve() in subshell.paths

    unset = analyze_shell_command(
        "F=a.txt; unset F; cat $F", workspace,
    )
    assert unset.unresolved == ("$F",)


def test_non_literal_assignment_stays_dynamic(workspace):
    for command in (
        "F=$OTHER; cat $F",
        'F="a b.txt"; cat $F',
        "F=*.txt; cat $F",
    ):
        analysis = analyze_shell_command(command, workspace)
        assert "$F" in analysis.unresolved
        assert analysis.paths == ()


def test_quoted_glob_is_a_literal_path(workspace):
    analysis = analyze_shell_command("touch '*.txt'", workspace)

    assert analysis.complete is True
    assert analysis.paths == ((workspace / "*.txt").resolve(),)


def test_tilde_expands_when_unquoted_and_not_when_quoted(workspace):
    expanded = analyze_shell_command("touch ~/tilde.txt", workspace)
    assert expanded.complete is True
    assert expanded.paths == (
        Path("~/tilde.txt").expanduser().resolve(),
    )

    literal = analyze_shell_command("touch '~/tilde.txt'", workspace)
    assert literal.complete is True
    assert literal.paths == (
        (workspace / "~/tilde.txt").resolve(),
    )


def test_restricted_path_is_detected(workspace):
    secret = workspace / ".env"
    secret.write_text("SECRET=1\n", encoding="utf-8")
    policy = FileScopePolicy(workspace, (".env",))
    reach = Shell().analyze_call(
        command="cat .env", working_dir=str(workspace),
    ).reach
    assert (
        PermissionManager(policy).classify_reach(reach)
        is FileScope.RESTRICTED
    )

    nested = Shell().analyze_call(
        command="echo $(cat .env)", working_dir=str(workspace),
    ).reach
    assert (
        PermissionManager(policy).classify_reach(nested)
        is FileScope.RESTRICTED
    )


def test_substitution_commands_are_analyzed_recursively(workspace):
    read = analyze_shell_command("echo $(cat a.txt)", workspace)

    assert read.complete is False
    assert read.forbidden is None
    assert (workspace / "a.txt").resolve() in read.paths

    mutating = analyze_shell_command("echo $(touch a.txt)", workspace)

    assert mutating.complete is False
    assert mutating.mutating is True
    assert (workspace / "a.txt").resolve() in mutating.paths

    nested = analyze_shell_command("echo $(cat $(cat b.txt))", workspace)

    assert (workspace / "b.txt").resolve() in nested.paths


def test_parse_error_and_empty_are_dangerous_and_incomplete(workspace):
    for command in ("cat 'unclosed", "", "   "):
        analysis = analyze_shell_command(command, workspace)
        assert analysis.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)
        assert analysis.complete is False


# ---------------------------------------------------------------------------
# Command semantics
# ---------------------------------------------------------------------------


def test_mutating_and_read_only_commands(workspace, outside):
    rm = analyze_shell_command("rm a.txt b.txt", workspace)
    assert rm.mutating is True
    assert rm.complete is True
    assert rm.paths == (
        (workspace / "a.txt").resolve(),
        (workspace / "b.txt").resolve(),
    )

    echo = analyze_shell_command("echo hi", workspace)
    assert echo.mutating is False
    assert echo.complete is True
    assert echo.paths == ()

    cat = analyze_shell_command("cat a.txt", workspace)
    assert cat.mutating is False
    assert cat.complete is True
    assert cat.paths == ((workspace / "a.txt").resolve(),)

    redirect = analyze_shell_command("cat a.txt > out.txt", workspace)
    assert redirect.mutating is True
    assert redirect.complete is True
    assert set(redirect.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "out.txt").resolve(),
    }


def test_bounded_mutating_command_shapes(workspace, outside):
    mkdir = analyze_shell_command("mkdir -p newdir", workspace)
    assert mkdir.complete is True
    assert mkdir.paths == ((workspace / "newdir").resolve(),)

    cp = analyze_shell_command("cp a.txt copy.txt", workspace)
    assert cp.mutating is True
    assert cp.complete is True
    assert set(cp.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "copy.txt").resolve(),
    }

    cp_tree = analyze_shell_command(
        "cp -r sub copied", workspace,
    )
    assert cp_tree.complete is True
    assert set(cp_tree.paths) == {
        (workspace / "sub").resolve(),
        (workspace / "copied").resolve(),
    }

    tee = analyze_shell_command("tee out.log", workspace)
    assert tee.mutating is True
    assert tee.complete is True
    assert tee.paths == ((workspace / "out.log").resolve(),)

    touch = analyze_shell_command(
        f"touch {outside}/new.txt", workspace,
    )
    assert touch.complete is True
    assert touch.paths == ((outside / "new.txt").resolve(),)


def test_git_commands_scope_repository(workspace, outside):
    status = analyze_shell_command("git status", workspace)
    assert status.mutating is False
    assert status.complete is True
    assert status.paths == (workspace.resolve(),)

    commit = analyze_shell_command(
        f"git -C {workspace} commit -m msg", outside,
    )
    assert commit.mutating is True
    assert commit.complete is True
    assert commit.paths == (workspace.resolve(),)


def test_sed_scripts_are_analyzed(workspace):
    read = analyze_shell_command("sed 's/a/b/' a.txt", workspace)
    assert read.permission == Permission(ActionType.EXECUTE, RiskLevel.SAFE)
    assert read.mutating is False
    assert read.complete is True
    assert read.paths == ((workspace / "a.txt").resolve(),)

    in_place = analyze_shell_command("sed -i 's/a/b/' a.txt", workspace)
    assert in_place.permission == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)
    assert in_place.mutating is True
    assert in_place.complete is True
    assert in_place.paths == ((workspace / "a.txt").resolve(),)

    expression = analyze_shell_command(
        "sed -e 's/a/b/' -e 'w out.txt' a.txt", workspace,
    )
    assert expression.permission == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)
    assert expression.complete is True
    assert set(expression.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "out.txt").resolve(),
    }

    read_file = analyze_shell_command("sed 'r other.txt' a.txt", workspace)
    assert read_file.complete is True
    assert set(read_file.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "other.txt").resolve(),
    }

    write_flag = analyze_shell_command(
        "sed 's/a/b/w out.txt' a.txt", workspace,
    )
    assert write_flag.mutating is True
    assert write_flag.complete is True
    assert (workspace / "out.txt").resolve() in write_flag.paths


def test_sed_in_place_backups_are_paths(workspace):
    analysis = analyze_shell_command(
        "sed -i.bak 's/a/b/' a.txt", workspace,
    )
    assert analysis.complete is True
    assert analysis.mutating is True
    assert set(analysis.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "a.txt.bak").resolve(),
    }

    long_flag = analyze_shell_command(
        "sed --in-place=.orig 's/a/b/' a.txt", workspace,
    )
    assert long_flag.complete is True
    assert set(long_flag.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "a.txt.orig").resolve(),
    }

    bsd_suffix = analyze_shell_command(
        "sed -i '' 's/a/b/' a.txt", workspace,
    )
    assert bsd_suffix.complete is True
    assert bsd_suffix.paths == ((workspace / "a.txt").resolve(),)

    bsd_extension = analyze_shell_command(
        "sed -i .bak 's/a/b/' a.txt", workspace,
    )
    assert bsd_extension.complete is True
    assert bsd_extension.mutating is True
    assert set(bsd_extension.paths) == {
        (workspace / "a.txt").resolve(),
        (workspace / "a.txt.bak").resolve(),
    }


def test_sed_bsd_and_gnu_option_forms(workspace):
    for command in (
        "sed -l 's/a/b/' a.txt",
        "sed -l 80 's/a/b/' a.txt",
        "sed -a -e 's/a/b/' a.txt",
        "sed -H -e 's/a/b/' a.txt",
    ):
        analysis = analyze_shell_command(command, workspace)
        assert analysis.complete is True
        assert analysis.permission == Permission(ActionType.EXECUTE, RiskLevel.SAFE)
        assert analysis.paths == ((workspace / "a.txt").resolve(),)


def test_sed_script_files_are_read_and_scanned(workspace):
    script = workspace / "fix.sed"
    script.write_text("s/a/b/\n", encoding="utf-8")
    read = analyze_shell_command("sed -f fix.sed a.txt", workspace)
    assert read.permission == Permission(ActionType.EXECUTE, RiskLevel.SAFE)
    assert read.complete is True
    assert set(read.paths) == {
        script.resolve(),
        (workspace / "a.txt").resolve(),
    }

    writer = workspace / "writer.sed"
    writer.write_text("w out.txt\n", encoding="utf-8")
    write = analyze_shell_command("sed -f writer.sed a.txt", workspace)
    assert write.permission == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)
    assert write.complete is True
    assert (workspace / "out.txt").resolve() in write.paths

    missing = analyze_shell_command(
        "sed -f missing.sed a.txt", workspace,
    )
    assert missing.complete is False
    assert missing.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


def test_sed_execution_or_unknown_scripts_are_dangerous(workspace):
    for command in (
        "sed 'e ls' a.txt",
        "sed 's/a/b/e' a.txt",
        "sed 'foo' a.txt",
        "sed 's/a/b' a.txt",
    ):
        analysis = analyze_shell_command(command, workspace)
        assert analysis.complete is False
        assert analysis.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)

    dynamic = analyze_shell_command("sed -e $S a.txt", workspace)
    assert dynamic.complete is False
    assert dynamic.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)
    assert dynamic.unresolved == ("$S",)

    missing_input = analyze_shell_command(
        "sed -i 's/a/b/'", workspace,
    )
    assert missing_input.complete is False
    assert missing_input.mutating is True


def test_interpreters_are_incomplete(workspace):
    awk = analyze_shell_command(
        "awk '{print $1}' a.txt", workspace,
    )
    assert awk.mutating is True
    assert awk.complete is False

    python = analyze_shell_command("python a.txt", workspace)
    assert python.mutating is True
    assert python.complete is False


def test_compound_and_wrapper_constructs_are_incomplete(workspace):
    for command in (
        "cd sub && touch newfile",
        "FOO=1 touch newfile",
        "sudo rm a.txt",
        "find . -name '*.py' -delete",
        "echo $(rm a.txt)",
        "echo `rm a.txt`",
    ):
        analysis = analyze_shell_command(command, workspace)
        assert analysis.complete is False
        assert analysis.mutating is True
        assert analysis.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


def test_heredoc_is_incomplete(workspace):
    analysis = analyze_shell_command(
        "cat <<'EOF'\nhello\nEOF", workspace,
    )
    assert analysis.complete is False


def test_herestring_is_not_a_file_path(workspace):
    literal = analyze_shell_command('cat <<< "hi"', workspace)
    assert literal.complete is True
    assert literal.permission == Permission(ActionType.EXECUTE, RiskLevel.SAFE)
    assert literal.paths == ()

    substituted = analyze_shell_command('cat <<< "$(ls)"', workspace)
    assert substituted.complete is False
    assert substituted.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


def test_unsupported_compounds_are_conservative_but_walked(workspace):
    for command in (
        "if true; then echo hi; fi",
        "for f in a b; do echo $f; done",
        "while true; do echo hi; done",
    ):
        analysis = analyze_shell_command(command, workspace)
        assert analysis.complete is False
        assert analysis.mutating is True
        assert analysis.permission == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)
        assert analysis.reason.startswith("unsupported syntax:")

    if_analysis = analyze_shell_command(
        "if true; then cat a.txt; fi", workspace,
    )
    assert (workspace / "a.txt").resolve() in if_analysis.paths

    nested_ban = analyze_shell_command(
        "while true; do nohup sleep 5; done", workspace,
    )
    assert nested_ban.permission == Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN)


# ---------------------------------------------------------------------------
# Permission classification
# ---------------------------------------------------------------------------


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
        "sed -n 1p file.txt",
        "echo 'rm'",
        'echo "a; b"',
    ],
)
def test_safe_commands(command):
    assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.SAFE)


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /tmp/x",
        "sudo ls",
        "git push",
        "git branch -D feature",
        "git checkout -- file.txt",
        "python x.py",
        "python -c 'print(1)'",
        "node script.js",
        "git -C /tmp push",
        "git --git-dir=/tmp/r commit -m x",
        "echo $(ls)",
        "echo `ls`",
        "cat 'unclosed",
        "",
    ],
)
def test_dangerous_commands(command):
    assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS)


@pytest.mark.parametrize(
    "command",
    [
        "echo hi > out.txt",
        "touch newfile",
        "mkdir newdir",
        "tee out.txt",
        "sed -i 's/a/b/' file.txt",
        "sed --in-place 's/a/b/' file.txt",
        "sed -ni 's/a/b/' file.txt",
        "sed -e 's/a/b/' -i file.txt",
    ],
)
def test_mutating_commands(command):
    assert classify_command(command) == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)


def test_shell_mutating_permission_matrix():
    manager = PermissionManager()
    for mode, scope, expected in [
        (PermissionMode.MANUAL, FileScope.WORKSPACE, Decision.ASK),
        (PermissionMode.AUTO, FileScope.WORKSPACE, Decision.ALLOW),
        (PermissionMode.MANUAL, FileScope.EXTERNAL, Decision.ASK),
        (PermissionMode.AUTO, FileScope.EXTERNAL, Decision.ASK),
        (PermissionMode.AUTO, FileScope.RESTRICTED, Decision.DENY),
    ]:
        assert (
            manager.decide(Permission(ActionType.EXECUTE, RiskLevel.MUTATING), scope, mode)
            is expected
        )
    assert Permission(ActionType.EXECUTE, RiskLevel.MUTATING).is_mutating is True


def _request(shell: Shell, command: str, cwd: Path):
    analysis = shell.analyze_call(command=command, working_dir=str(cwd))
    return resolve_lock_request(analysis.permission, analysis.reach)


def test_lock_request_follows_completeness_rule(workspace, outside):
    shell = Shell()

    complete = _request(shell, "touch a.txt b.txt", workspace)
    assert complete.writes == (
        (workspace / "a.txt").resolve(),
        (workspace / "b.txt").resolve(),
    )
    assert complete.reads == ()

    external = _request(shell, "touch newfile", outside)
    assert external.writes == ((outside / "newfile").resolve(),)

    read = _request(shell, "cat a.txt", workspace)
    assert read.reads == ((workspace / "a.txt").resolve(),)
    assert read.writes == ()

    incomplete = _request(shell, "rm *.txt", workspace)
    assert workspace.resolve() in incomplete.writes

    mixed = _request(shell, "cat a.txt > out.txt", workspace)
    assert mixed.reads == ((workspace / "a.txt").resolve(),)
    assert mixed.writes == ((workspace / "out.txt").resolve(),)

    dynamic_read = _request(shell, "cat $FILE", workspace)
    assert dynamic_read.read_any is True
    assert dynamic_read.exclusive is False
    assert dynamic_read.writes == ()


@pytest.mark.asyncio
async def test_shell_mutating_write_is_checkpointed_in_auto_mode(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.txt").write_text("a\n", encoding="utf-8")
    registry = ToolRegistry()
    registry.register(Shell())
    checkpoints: list[str] = []
    manager = ToolManager(
        registry,
        checkpoint_cb=lambda tool, params: (
            checkpoints.append(tool.name) or "ck"
        ),
        scope_policy=FileScopePolicy(workspace),
    )
    state = AgentState(permission_mode=PermissionMode.AUTO)
    call = ToolCall(
        "c1",
        "shell",
        {
            "command": "echo hi > out.txt",
            "working_dir": str(workspace),
        },
    )

    prepared = manager.prepare_call(call, state)
    assert isinstance(prepared, DirectCall)
    assert prepared.decision.permission == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)
    assert prepared.decision.decision is Decision.ALLOW
    assert prepared.decision.mutating is True

    result, effect = await manager.finish_call(prepared, state=state)
    assert result.success
    assert effect.value == "continue"
    assert (workspace / "out.txt").read_text(encoding="utf-8") == "hi\n"
    assert checkpoints == ["shell"]

    read_call = ToolCall(
        "c2",
        "shell",
        {
            "command": "cat a.txt",
            "working_dir": str(workspace),
        },
    )
    read_decision = manager.decision_for(read_call, state)
    assert read_decision.permission == Permission(ActionType.EXECUTE, RiskLevel.SAFE)
    assert read_decision.mutating is False

    manual_state = AgentState()
    manual = manager.decision_for(
        ToolCall(
            "c3",
            "shell",
            {
                "command": "echo hi > out.txt",
                "working_dir": str(workspace),
            },
        ),
        manual_state,
    )
    assert manual.permission == Permission(ActionType.EXECUTE, RiskLevel.MUTATING)
    assert manual.decision is Decision.ASK

# ---------------------------------------------------------------------------
# Reach direction and single analysis
# ---------------------------------------------------------------------------


def test_command_directions_are_tracked(workspace):
    read = analyze_shell_command("cat a.txt", workspace)
    assert read.reach.read == ((workspace / "a.txt").resolve(),)
    assert read.reach.write == ()

    redirect = analyze_shell_command("cat a.txt > out.txt", workspace)
    assert redirect.reach.read == ((workspace / "a.txt").resolve(),)
    assert redirect.reach.write == ((workspace / "out.txt").resolve(),)

    copy = analyze_shell_command("cp a.txt b.txt", workspace)
    assert copy.reach.read == ((workspace / "a.txt").resolve(),)
    assert copy.reach.write == ((workspace / "b.txt").resolve(),)

    move = analyze_shell_command("mv a.txt b.txt", workspace)
    assert set(move.reach.write) == {
        (workspace / "a.txt").resolve(),
        (workspace / "b.txt").resolve(),
    }
    assert move.reach.read == ()

    in_place = analyze_shell_command("sed -i 's/a/b/' a.txt", workspace)
    assert in_place.reach.read == ()
    assert in_place.reach.write == ((workspace / "a.txt").resolve(),)

    commit = analyze_shell_command("git commit -m x", workspace)
    assert commit.reach.write == (workspace.resolve(),)
    status = analyze_shell_command("git status", workspace)
    assert status.reach.read == (workspace.resolve(),)


@pytest.mark.asyncio
async def test_gated_shell_call_analyzes_once(workspace, monkeypatch):
    shell = Shell()
    calls = 0
    original = shell._analyze

    def counting(kwargs):
        nonlocal calls
        calls += 1
        return original(kwargs)

    monkeypatch.setattr(shell, "_analyze", counting)
    registry = ToolRegistry()
    registry.register(shell)
    manager = ToolManager(
        registry, scope_policy=FileScopePolicy(workspace),
    )
    state = AgentState(permission_mode=PermissionMode.AUTO)
    call = ToolCall(
        "c1",
        "shell",
        {
            "command": "touch new.txt",
            "working_dir": str(workspace),
        },
    )
    prepared = manager.prepare_call(call, state)
    assert isinstance(prepared, DirectCall)
    assert prepared.decision.analysis is not None

    result, _ = await manager.finish_call(prepared, state=state)
    assert result.success
    assert calls == 1


@pytest.mark.asyncio
async def test_denied_shell_call_analyzes_once(workspace, monkeypatch):
    shell = Shell()
    calls = 0
    original = shell._analyze

    def counting(kwargs):
        nonlocal calls
        calls += 1
        return original(kwargs)

    monkeypatch.setattr(shell, "_analyze", counting)
    registry = ToolRegistry()
    registry.register(shell)
    manager = ToolManager(
        registry, scope_policy=FileScopePolicy(workspace),
    )
    state = AgentState()
    call = ToolCall(
        "c1",
        "shell",
        {
            "command": "sleep 5 &",
            "working_dir": str(workspace),
        },
    )
    prepared = manager.prepare_call(call, state)
    assert isinstance(prepared, DirectCall)
    result, _ = await manager.finish_call(prepared, state=state)
    assert not result.success
    assert "background" in (result.error or "")
    assert calls == 1


"""File scope — placing a path, and the tool that reports where it reaches.

:class:`~toddler.tools.policy.FileScopePolicy` answers the question a
inherent permission cannot: *where* does this call reach.  A file inside the
workspace is the agent's own ground, a file outside it is the user's call,
and a restricted file is nobody's — the policy is what makes ``.env`` a
refusal rather than a confirmation prompt.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from toddler.agent.state import AgentState
from toddler.tools import create_default_registry
from toddler.tools.base import BaseTool, ToolCall, ToolResult
from toddler.tools.manager import ToolManager
from toddler.tools.policy import (
    Decision,
    FileScope,
    FileScopePolicy,
    PermissionManager,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A workspace with a ``.env``, a secrets directory, and a module."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("x = 1\n")
    (tmp_path / ".env").write_text("API_KEY=secret\n")
    (tmp_path / ".env.local").write_text("DEBUG=1\n")
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "key.pem").write_text("-----BEGIN\n")
    return tmp_path


@pytest.fixture
def policy(workspace: Path) -> FileScopePolicy:
    return FileScopePolicy(workspace, (".env", ".env.local", "secrets"))


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------


class TestClassify:
    """The three places a path can be, and the two spellings of each."""

    def test_the_root_itself_is_the_workspace(self, policy, workspace):
        assert policy.classify(workspace) is FileScope.WORKSPACE

    def test_a_file_beneath_the_root_is_the_workspace(self, policy, workspace):
        assert policy.classify(workspace / "pkg" / "mod.py") is FileScope.WORKSPACE

    def test_a_relative_path_lands_where_the_tool_would_read_it(
        self, policy, workspace, monkeypatch
    ):
        """Tools resolve their arguments against the process working
        directory, so the policy has to place them the same way."""
        monkeypatch.chdir(workspace)
        assert policy.classify("pkg/mod.py") is FileScope.WORKSPACE

    def test_an_escape_by_dotdot_leaves_the_workspace(self, policy, workspace):
        assert policy.classify(workspace / ".." / "elsewhere") is FileScope.EXTERNAL

    def test_outside_the_root_is_external(self, policy):
        assert policy.classify("/etc/hosts") is FileScope.EXTERNAL

    def test_a_sibling_of_the_root_is_external(self, policy, workspace):
        assert policy.classify(workspace.parent / "other") is FileScope.EXTERNAL

    def test_a_prefix_that_only_looks_inside_is_external(self, policy, workspace):
        """``/ws-other`` starts with ``/ws`` as a string and is not in it."""
        assert policy.classify(f"{workspace}-other") is FileScope.EXTERNAL


class TestRestricted:
    """Restricted beats both — a file is refused, a directory is refused
    down its whole subtree."""

    def test_a_listed_file_is_restricted(self, policy, workspace):
        assert policy.classify(workspace / ".env") is FileScope.RESTRICTED

    def test_a_beneath_a_listed_directory_is_restricted(self, policy, workspace):
        assert policy.classify(workspace / "secrets" / "key.pem") is FileScope.RESTRICTED

    def test_a_sibling_with_a_shared_prefix_is_not(self, policy, workspace):
        (workspace / "secrets.txt").write_text("notes\n")
        assert policy.classify(workspace / "secrets.txt") is FileScope.WORKSPACE

    def test_a_restricted_path_that_does_not_exist_yet_is_still_restricted(
        self, policy, workspace
    ):
        """``echo x > .env`` writes a file that is not there yet."""
        assert policy.classify(workspace / ".env") is FileScope.RESTRICTED

    def test_an_absolute_entry_is_restricted_from_anywhere(self, workspace):
        outside = workspace.parent / "known-secret"
        outside.write_text("s\n")
        policy = FileScopePolicy(workspace, (str(outside),))
        assert policy.classify(outside) is FileScope.RESTRICTED

    def test_a_home_entry_expands_to_home(self, workspace):
        policy = FileScopePolicy(workspace, ("~/.toddler/.env",))
        target = Path.home() / ".toddler" / ".env"
        assert policy.classify(target) is FileScope.RESTRICTED

    def test_a_restricted_entry_written_through_a_symlink(self, workspace):
        """The entry may itself be a link; the tree it points at is what
        gets opened, so that is what is restricted."""
        target = workspace.parent / "real-secrets"
        target.mkdir()
        (target / "key.pem").write_text("-----BEGIN\n")
        link = workspace / "linked"
        link.symlink_to(target)

        policy = FileScopePolicy(workspace, ("./linked",))
        assert policy.classify(link / "key.pem") is FileScope.RESTRICTED

    def test_a_listed_file_swapped_for_a_link_out_stays_restricted(self, policy, workspace):
        """The resolved reading follows the link out of the workspace and
        would say "external — ask"; the lexical one knows the user listed
        this path, so the answer is still no."""
        secret = workspace.parent / "elsewhere.txt"
        secret.write_text("s\n")
        env = workspace / ".env"
        env.unlink()
        env.symlink_to(secret)

        assert policy.classify(env) is FileScope.RESTRICTED


class TestSymlinkedPrefix:
    """A path spelled through a link is the path the tool opens — on macOS
    ``/tmp`` and ``/home`` are links, so this is every temp directory and
    every home directory reached by its short name.

    Root and entries are resolved at construction and every classified
    path is resolved too, which is what makes the two spellings agree.
    Resolving only one side would make an entire workspace read as
    external — a wall of prompts rather than a hole, but a wall all the
    same.
    """

    @pytest.fixture
    def linked(self, tmp_path: Path):
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "linked"
        link.symlink_to(real)
        (real / ".env").write_text("k\n")
        (real / "mod.py").write_text("x = 1\n")
        return real, link

    @pytest.mark.parametrize("spell_root", ["real", "linked"])
    def test_both_spellings_land_in_the_same_scope(self, linked, spell_root):
        real, link = linked
        policy = FileScopePolicy(real if spell_root == "real" else link, (".env",))

        assert policy.classify(link / "mod.py") is FileScope.WORKSPACE
        assert policy.classify(real / "mod.py") is FileScope.WORKSPACE
        assert policy.classify(link / ".env") is FileScope.RESTRICTED
        assert policy.classify(real / ".env") is FileScope.RESTRICTED
        assert policy.classify("/etc/hosts") is FileScope.EXTERNAL


class TestClassifyMany:
    """One call can name several paths; the strictest of them decides."""

    def test_no_paths_is_the_workspace(self, policy):
        assert policy.classify_many([]) is FileScope.WORKSPACE

    def test_all_inside_is_the_workspace(self, policy, workspace):
        assert (
            policy.classify_many([workspace, workspace / "pkg"])
            is FileScope.WORKSPACE
        )

    def test_one_external_makes_the_call_external(self, policy, workspace):
        assert (
            policy.classify_many([workspace / "pkg", "/etc/hosts"])
            is FileScope.EXTERNAL
        )

    def test_one_restricted_makes_the_call_restricted(self, policy, workspace):
        assert (
            policy.classify_many([workspace / "pkg", "/etc/hosts", workspace / ".env"])
            is FileScope.RESTRICTED
        )


class TestRestrictedMatch:
    """The denial names the path it refused, so the model knows which
    argument was the problem."""

    def test_names_the_matched_path(self, policy, workspace):
        match = policy.restricted_match([workspace / "pkg", workspace / ".env"])
        assert match == workspace / ".env"

    def test_is_none_when_nothing_matches(self, policy, workspace):
        assert policy.restricted_match([workspace / "pkg"]) is None


class TestUnusableInput:
    """A classifier runs on model-authored arguments before the call is
    dispatched — bad input has to answer, not raise."""

    @pytest.mark.parametrize(
        "value",
        [None, "", "   ", "~nosuchuser/x", "a\x00b"],
    )
    def test_an_unplaceable_path_asks_rather_than_raising(self, policy, value):
        assert policy.classify(value) is FileScope.EXTERNAL

    def test_an_entry_that_cannot_be_resolved_is_dropped(self, workspace):
        policy = FileScopePolicy(workspace, ("~nosuchuser/x", "", "   "))
        assert policy.restricted == ()

    def test_a_path_like_object_is_accepted(self, policy, workspace):
        assert policy.classify(workspace / ".env") is FileScope.RESTRICTED


# ---------------------------------------------------------------------------
# The tool side
# ---------------------------------------------------------------------------


class ProbeTool(BaseTool):
    """A tool that names one file, to exercise the default implementation."""

    name = "probe"
    description = "Touch a file."
    parameters = {
        "type": "object",
        "properties": {"file_path": {"type": "string"}},
    }
    path_params = ("file_path",)

    async def execute(self, **kwargs) -> ToolResult:  # pragma: no cover
        return ToolResult(self.name, True, "")


class TestToolScope:
    """A tool reports the paths its call names; the permission manager
    owns the policy that places them."""

    @pytest.fixture
    def manager(self, policy):
        return PermissionManager(policy)

    def test_declared_paths_are_placed(self, manager, workspace):
        tool = ProbeTool()
        assert (
            manager.classify_reach(
                tool.analyze_call(
                    file_path=str(workspace / ".env"),
                ).reach
            )
            is FileScope.RESTRICTED
        )
        assert (
            manager.classify_reach(
                tool.analyze_call(
                    file_path=str(workspace / "pkg" / "mod.py"),
                ).reach
            )
            is FileScope.WORKSPACE
        )
        assert (
            manager.classify_reach(
                tool.analyze_call(file_path="/etc/hosts").reach
            )
            is FileScope.EXTERNAL
        )

    def test_a_tool_that_names_no_file_is_the_workspace(self, manager):
        assert (
            manager.classify_reach(ProbeTool().analyze_call().reach)
            is FileScope.WORKSPACE
        )

    def test_a_manager_built_without_a_policy_falls_back_to_the_working_directory(
        self, workspace, monkeypatch
    ):
        """A bare manager — a test double, a boundary with no session —
        still answers; the answer is just about wherever the process is."""
        monkeypatch.chdir(workspace)
        manager = PermissionManager()
        reach = ProbeTool().analyze_call(file_path=".env").reach
        assert manager.classify_reach(reach) is FileScope.RESTRICTED


class TestRestrictedPathsConfig:
    """Which paths are off-limits is configuration, and its default is the
    reason the feature exists: the secrets a project keeps out of git."""

    def test_the_defaults_list_the_env_files(self):
        from toddler.config import defaults

        assert ".env" in defaults.RESTRICTED_PATHS
        assert ".env.local" in defaults.RESTRICTED_PATHS
        assert "~/.toddler/.env" in defaults.RESTRICTED_PATHS

    def test_an_unset_variable_takes_the_defaults(self, monkeypatch):
        from toddler.config import defaults
        from toddler.config.settings import Settings

        monkeypatch.delenv("TODDLER_RESTRICTED_PATHS", raising=False)
        assert Settings().restricted_paths == defaults.RESTRICTED_PATHS

    def test_the_variable_replaces_the_list(self, monkeypatch):
        import os

        from toddler.config.settings import Settings

        monkeypatch.setenv(
            "TODDLER_RESTRICTED_PATHS",
            os.pathsep.join(["~/keys", " notes.md ", "vault"]),
        )
        assert Settings().restricted_paths == ("~/keys", "notes.md", "vault")

    def test_a_blank_variable_is_unset_not_an_empty_list(self, monkeypatch):
        """A stray ``TODDLER_RESTRICTED_PATHS=`` must not quietly unprotect
        the files the defaults exist to keep the agent out of."""
        from toddler.config import defaults
        from toddler.config.settings import Settings

        monkeypatch.setenv("TODDLER_RESTRICTED_PATHS", "   ")
        assert Settings().restricted_paths == defaults.RESTRICTED_PATHS


class TestSessionWiring:
    """The session is what knows the working directory, and the settings
    are what know which paths are off-limits — this is the join between
    them, and the only place the two meet.

    Driven all the way through a turn, because that is where a mistake in
    the joining shows up: the real ``read_file`` tool, the session's own
    policy, the loop's gate.
    """

    @pytest.fixture
    def settings(self, tmp_path):
        from toddler.config.settings import Settings

        return Settings(
            session_dir=tmp_path, restricted_paths=(".env",),
        )

    @pytest.fixture
    def storage(self, tmp_path):
        from toddler.session.database import SQLiteDatabase
        from toddler.session.storage import StorageManager

        db = SQLiteDatabase(tmp_path / "sessions.db")
        db.open()
        return StorageManager(db)

    async def test_a_restricted_read_never_reaches_the_tool(
        self, tmp_path, settings, storage
    ):
        from tests.mocks import make_mock_llm, text_response, tool_use_response
        from toddler.agent.events import AgentPaused, ToolCallEnd
        from toddler.session.manager import SessionManager

        (tmp_path / ".env").write_text("API_KEY=secret\n")
        llm = make_mock_llm(
            tool_use_response(
                "read_file", {"file_path": str(tmp_path / ".env")}
            ),
            text_response("Understood."),
        )
        mgr = SessionManager(settings, storage, llm, repo_root=tmp_path)
        await mgr.resolve()

        events = [event async for event in mgr.process_turn("read .env")]

        assert not [e for e in events if isinstance(e, AgentPaused)]
        ends = [e for e in events if isinstance(e, ToolCallEnd)]
        assert len(ends) == 1
        assert not ends[0].result.success
        assert "restricted" in ends[0].result.error


class TestPolicyWiring:
    """The tool boundary hands the session's policy to its permission
    manager — the only place a call's paths are placed, so every tool is
    judged against the workspace the session was given."""

    def test_the_manager_places_calls_with_the_sessions_policy(
        self, workspace,
    ):
        policy = FileScopePolicy(workspace, (".env",))
        manager = ToolManager(
            create_default_registry(), scope_policy=policy,
        )
        call = ToolCall(
            tool_id="c1",
            tool_name="read_file",
            parameters={"file_path": str(workspace / ".env")},
        )
        assert (
            manager.decision_for(call, AgentState()).decision
            is Decision.DENY
        )

    def test_without_a_policy_the_working_directory_is_the_workspace(
        self, workspace, monkeypatch,
    ):
        """Bare construction is the boundary's contract; the fallback keeps
        every call placeable rather than raising when the gate asks."""
        monkeypatch.chdir(workspace)
        manager = ToolManager(create_default_registry())
        call = ToolCall(
            tool_id="c1",
            tool_name="read_file",
            parameters={"file_path": ".env"},
        )
        assert (
            manager.decision_for(call, AgentState()).decision
            is Decision.DENY
        )

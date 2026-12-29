"""Per-path mutation locks — overlapping mutations serialize."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from toddler.agent.state import AgentState
from toddler.tools.base import BaseTool, ToolCall, ToolResult
from toddler.tools.builtin.shell import Shell
from toddler.tools.locks import PathLockTable, resolve_lock_paths
from toddler.tools.manager import ToolDecision, ToolManager
from toddler.tools.policy import ActionType, Decision, Permission, RiskLevel
from toddler.tools.registry import ToolRegistry

# ---------------------------------------------------------------------------
# Path lock table
# ---------------------------------------------------------------------------


async def _hold(
    table: PathLockTable,
    paths: list[Path] | None,
    label: str,
    log: list[str],
    *,
    entered: asyncio.Event | None = None,
    release: asyncio.Event | None = None,
) -> None:
    """Reserve *paths*, logging enter/exit around an optional gate."""
    async with table.acquire(paths):
        log.append(f"enter:{label}")
        if entered is not None:
            entered.set()
        if release is not None:
            await release.wait()
        log.append(f"exit:{label}")


def test_resolve_lock_paths_canonicalizes_aliases(tmp_path, monkeypatch):
    target = tmp_path / "real.txt"
    target.write_text("x", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    monkeypatch.chdir(tmp_path)

    assert resolve_lock_paths([target]) == (target.resolve(),)
    assert resolve_lock_paths([link]) == (target.resolve(),)
    assert resolve_lock_paths(["real.txt"]) == (target.resolve(),)
    assert resolve_lock_paths([]) == ()
    assert resolve_lock_paths(["$FILE", target]) is None
    assert resolve_lock_paths(["~nosuchuser/file"]) is None


@pytest.mark.asyncio
async def test_table_serializes_same_path(tmp_path):
    table = PathLockTable()
    path = (tmp_path / "a.txt").resolve()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    first = asyncio.create_task(
        _hold(table, [path], "one", log, entered=entered, release=release),
    )
    await asyncio.wait_for(entered.wait(), 5)

    second = asyncio.create_task(_hold(table, [path], "two", log))
    await asyncio.sleep(0)
    assert log == ["enter:one"]
    assert not second.done()

    release.set()
    await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert log == ["enter:one", "exit:one", "enter:two", "exit:two"]


@pytest.mark.asyncio
async def test_table_directory_conflicts_with_descendant(tmp_path):
    table = PathLockTable()
    directory = tmp_path.resolve()
    child = (tmp_path / "a.txt").resolve()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    holder = asyncio.create_task(
        _hold(
            table, [directory], "dir", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)

    waiter = asyncio.create_task(_hold(table, [child], "file", log))
    await asyncio.sleep(0)
    assert log == ["enter:dir"]

    release.set()
    await asyncio.wait_for(asyncio.gather(holder, waiter), 5)
    assert log == ["enter:dir", "exit:dir", "enter:file", "exit:file"]


@pytest.mark.asyncio
async def test_table_allows_disjoint_siblings(tmp_path):
    table = PathLockTable()
    first_path = (tmp_path / "a.txt").resolve()
    second_path = (tmp_path / "b.txt").resolve()
    log: list[str] = []
    first_entered = asyncio.Event()
    second_entered = asyncio.Event()
    first_release = asyncio.Event()
    second_release = asyncio.Event()
    first = asyncio.create_task(
        _hold(
            table, [first_path], "a", log,
            entered=first_entered, release=first_release,
        ),
    )
    second = asyncio.create_task(
        _hold(
            table, [second_path], "b", log,
            entered=second_entered, release=second_release,
        ),
    )
    await asyncio.wait_for(first_entered.wait(), 5)
    await asyncio.wait_for(second_entered.wait(), 5)

    assert sorted(log) == ["enter:a", "enter:b"]
    assert not first.done()
    assert not second.done()

    first_release.set()
    second_release.set()
    await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert sorted(log) == ["enter:a", "enter:b", "exit:a", "exit:b"]


@pytest.mark.asyncio
async def test_table_empty_request_is_a_noop():
    table = PathLockTable()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    holder = asyncio.create_task(
        _hold(
            table, None, "exclusive", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)

    await asyncio.wait_for(_hold(table, [], "empty", log), 5)
    assert log == ["enter:exclusive", "enter:empty", "exit:empty"]

    release.set()
    await asyncio.wait_for(holder, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("exclusive_first", [True, False])
async def test_table_exclusive_conflicts_with_specific(
    tmp_path, exclusive_first,
):
    table = PathLockTable()
    path = (tmp_path / "a.txt").resolve()
    first_paths = None if exclusive_first else [path]
    second_paths = [path] if exclusive_first else None
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    first = asyncio.create_task(
        _hold(
            table, first_paths, "first", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)

    second = asyncio.create_task(
        _hold(table, second_paths, "second", log),
    )
    await asyncio.sleep(0)
    assert log == ["enter:first"]

    release.set()
    await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert log == ["enter:first", "exit:first", "enter:second", "exit:second"]


@pytest.mark.asyncio
async def test_table_multi_path_acquire_is_atomic(tmp_path):
    table = PathLockTable()
    first_path = (tmp_path / "a.txt").resolve()
    second_path = (tmp_path / "b.txt").resolve()
    log: list[str] = []
    blocker_entered = asyncio.Event()
    blocker_release = asyncio.Event()
    blocker = asyncio.create_task(
        _hold(
            table, [second_path], "b", log,
            entered=blocker_entered, release=blocker_release,
        ),
    )
    await asyncio.wait_for(blocker_entered.wait(), 5)

    multi = asyncio.create_task(
        _hold(table, [first_path, second_path], "multi", log),
    )
    await asyncio.sleep(0)
    assert "enter:multi" not in log

    # The blocked multi-path request must not be holding a.
    await asyncio.wait_for(_hold(table, [first_path], "a", log), 5)
    assert log == ["enter:b", "enter:a", "exit:a"]

    blocker_release.set()
    await asyncio.wait_for(asyncio.gather(blocker, multi), 5)
    assert log[-2:] == ["enter:multi", "exit:multi"]


@pytest.mark.asyncio
async def test_table_cancelled_waiter_leaves_no_entry(tmp_path):
    table = PathLockTable()
    path = (tmp_path / "a.txt").resolve()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    holder = asyncio.create_task(
        _hold(table, [path], "holder", log, entered=entered, release=release),
    )
    await asyncio.wait_for(entered.wait(), 5)

    waiter = asyncio.create_task(_hold(table, [path], "waiter", log))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter

    release.set()
    await asyncio.wait_for(holder, 5)
    await asyncio.wait_for(_hold(table, [path], "later", log), 5)
    assert "enter:waiter" not in log
    assert log[-2:] == ["enter:later", "exit:later"]


@pytest.mark.asyncio
async def test_table_holder_cancellation_releases(tmp_path):
    table = PathLockTable()
    path = (tmp_path / "a.txt").resolve()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    holder = asyncio.create_task(
        _hold(table, [path], "holder", log, entered=entered, release=release),
    )
    await asyncio.wait_for(entered.wait(), 5)

    holder.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holder
    await asyncio.wait_for(_hold(table, [path], "later", log), 5)


@pytest.mark.asyncio
async def test_table_holder_exception_releases(tmp_path):
    table = PathLockTable()
    path = (tmp_path / "a.txt").resolve()

    async def failing() -> None:
        async with table.acquire([path]):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await failing()
    log: list[str] = []
    await asyncio.wait_for(_hold(table, [path], "later", log), 5)
    assert log == ["enter:later", "exit:later"]


# ---------------------------------------------------------------------------
# Manager integration
# ---------------------------------------------------------------------------


class _PathTool(BaseTool):
    """An event-gated mutating tool whose reach is ``file_path``."""

    name = "path_tool"
    description = "Event-gated path tool"
    parameters = {
        "type": "object",
        "properties": {
            "file_path": {"type": "string"},
            "key": {"type": "string"},
        },
    }
    path_params = ("file_path",)
    permission = Permission(ActionType.WRITE, RiskLevel.MUTATING)

    def __init__(self) -> None:
        self._entered: dict[str, asyncio.Event] = {}
        self._release: dict[str, asyncio.Event] = {}
        self.log: list[str] = []
        self.fail_keys: set[str] = set()

    def entered(self, path: Path | str) -> asyncio.Event:
        return self._entered.setdefault(str(path), asyncio.Event())

    def release(self, path: Path | str) -> asyncio.Event:
        return self._release.setdefault(str(path), asyncio.Event())

    async def execute(
        self,
        file_path: str,
        key: str | None = None,
        *,
        agent_state: AgentState | None = None,
    ) -> ToolResult:
        label = key if key is not None else file_path
        self.log.append(f"start:{label}")
        self.entered(file_path).set()
        try:
            await self.release(file_path).wait()
        except asyncio.CancelledError:
            self.log.append(f"cancel:{label}")
            raise
        if label in self.fail_keys:
            raise RuntimeError("boom")
        self.log.append(f"end:{label}")
        return ToolResult(
            tool_name=self.name,
            success=True,
            output=f"done:{label}",
        )


class _ReadPathTool(_PathTool):
    name = "path_read"
    permission = Permission(ActionType.READ, RiskLevel.SAFE)


class _ExplodingScopeTool(_PathTool):
    name = "exploding_scope"

    def get_scope_paths(self, **kwargs) -> list[Path]:
        raise RuntimeError("cannot resolve paths")


class _NoScopeTool(_PathTool):
    name = "no_scope"
    path_params = ()


def _manager(*tools: BaseTool, checkpoint_cb=None) -> ToolManager:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return ToolManager(registry, checkpoint_cb=checkpoint_cb)


_DEFAULT_PERMISSION = Permission(ActionType.WRITE, RiskLevel.MUTATING)


def _execution(
    manager: ToolManager,
    tool_name: str,
    path: Path | str,
    *,
    key: str | None = None,
    call_id: str = "c1",
    permission: Permission = _DEFAULT_PERMISSION,
) -> asyncio.Task[ToolResult]:
    params = {"file_path": str(path)}
    if key is not None:
        params["key"] = key
    call = ToolCall(call_id, tool_name, params)
    decision = ToolDecision(permission, Decision.ALLOW)
    return asyncio.create_task(
        manager.execute(call, state=AgentState(), decision=decision),
    )


@pytest.mark.asyncio
async def test_manager_serializes_same_path_with_checkpoint_locked(tmp_path):
    tool = _PathTool()
    checkpoints: list[str] = []
    manager = _manager(
        tool,
        checkpoint_cb=lambda _tool, params: (
            checkpoints.append(params["file_path"]) or "ck"
        ),
    )
    path = tmp_path / "shared.txt"
    release = tool.release(path)
    first = _execution(manager, tool.name, path, key="one", call_id="c1")
    await asyncio.wait_for(tool.entered(path).wait(), 5)
    assert checkpoints == [str(path)]

    second = _execution(manager, tool.name, path, key="two", call_id="c2")
    await asyncio.sleep(0)
    assert tool.log == ["start:one"]
    assert checkpoints == [str(path)]

    release.set()
    results = await asyncio.wait_for(
        asyncio.gather(first, second), 5,
    )
    assert all(result.success for result in results)
    assert tool.log == ["start:one", "end:one", "start:two", "end:two"]
    assert checkpoints == [str(path), str(path)]


@pytest.mark.asyncio
async def test_manager_allows_disjoint_paths_to_overlap(tmp_path):
    tool = _PathTool()
    manager = _manager(tool)
    first_path = tmp_path / "a.txt"
    second_path = tmp_path / "b.txt"
    first_release = tool.release(first_path)
    second_release = tool.release(second_path)
    first = _execution(manager, tool.name, first_path, key="a")
    await asyncio.wait_for(tool.entered(first_path).wait(), 5)
    second = _execution(manager, tool.name, second_path, key="b")
    await asyncio.wait_for(tool.entered(second_path).wait(), 5)

    assert tool.log == ["start:a", "start:b"]
    first_release.set()
    second_release.set()
    results = await asyncio.wait_for(
        asyncio.gather(first, second), 5,
    )
    assert all(result.success for result in results)
    assert sorted(tool.log) == ["end:a", "end:b", "start:a", "start:b"]


@pytest.mark.asyncio
async def test_manager_directory_lock_covers_child_file(tmp_path):
    tool = _PathTool()
    manager = _manager(tool)
    repo = tmp_path / "repo"
    repo.mkdir()
    child = repo / "file.txt"
    repo_release = tool.release(repo)
    child_release = tool.release(child)
    child_release.set()
    first = _execution(manager, tool.name, repo, key="repo")
    await asyncio.wait_for(tool.entered(repo).wait(), 5)

    second = _execution(manager, tool.name, child, key="child")
    await asyncio.sleep(0)
    assert tool.log == ["start:repo"]

    repo_release.set()
    await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert tool.log == ["start:repo", "end:repo", "start:child", "end:child"]


@pytest.mark.asyncio
async def test_manager_symlink_alias_serializes(tmp_path):
    target = tmp_path / "real.txt"
    target.write_text("x", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    tool = _PathTool()
    manager = _manager(tool)
    target_release = tool.release(target)
    link_release = tool.release(link)
    link_release.set()
    first = _execution(manager, tool.name, target, key="one")
    await asyncio.wait_for(tool.entered(target).wait(), 5)

    second = _execution(manager, tool.name, link, key="two")
    await asyncio.sleep(0)
    assert tool.log == ["start:one"]

    target_release.set()
    await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert tool.log == ["start:one", "end:one", "start:two", "end:two"]


@pytest.mark.asyncio
async def test_manager_does_not_lock_non_mutating_read(tmp_path):
    writer = _PathTool()
    reader = _ReadPathTool()
    manager = _manager(writer, reader)
    path = tmp_path / "shared.txt"
    write_release = writer.release(path)
    read_release = reader.release(path)
    read_release.set()
    write_task = _execution(manager, writer.name, path, key="write")
    await asyncio.wait_for(writer.entered(path).wait(), 5)

    read_result = await asyncio.wait_for(
        _execution(
            manager, reader.name, path, key="read",
            permission=Permission(ActionType.READ, RiskLevel.SAFE),
        ),
        5,
    )
    assert read_result.success
    assert reader.log == ["start:read", "end:read"]
    assert not write_task.done()

    write_release.set()
    assert (await asyncio.wait_for(write_task, 5)).success


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback_cls", [_ExplodingScopeTool, _NoScopeTool])
async def test_manager_unresolved_paths_use_exclusive_lock(
    tmp_path, fallback_cls,
):
    fallback = fallback_cls()
    normal = _PathTool()
    manager = _manager(fallback, normal)
    path = tmp_path / "a.txt"
    fallback_release = fallback.release(path)
    normal_release = normal.release(path)
    normal_release.set()
    first = _execution(manager, fallback.name, path, key="first")
    await asyncio.wait_for(fallback.entered(path).wait(), 5)

    second = _execution(manager, normal.name, path, key="second")
    await asyncio.sleep(0)
    assert normal.log == []

    fallback_release.set()
    results = await asyncio.wait_for(
        asyncio.gather(first, second), 5,
    )
    assert all(result.success for result in results)
    assert normal.log == ["start:second", "end:second"]


@pytest.mark.asyncio
async def test_manager_releases_lock_after_tool_exception(tmp_path):
    tool = _PathTool()
    tool.fail_keys.add("bad")
    manager = _manager(tool)
    path = tmp_path / "a.txt"
    tool.release(path).set()

    failed = await asyncio.wait_for(
        _execution(manager, tool.name, path, key="bad"), 5,
    )
    assert failed.success is False
    assert "boom" in (failed.error or "")

    succeeded = await asyncio.wait_for(
        _execution(manager, tool.name, path, key="good", call_id="c2"), 5,
    )
    assert succeeded.success
    assert tool.log == ["start:bad", "start:good", "end:good"]


@pytest.mark.asyncio
async def test_manager_releases_lock_on_task_cancellation(tmp_path):
    tool = _PathTool()
    manager = _manager(tool)
    path = tmp_path / "a.txt"
    release = tool.release(path)
    first = _execution(manager, tool.name, path, key="one")
    await asyncio.wait_for(tool.entered(path).wait(), 5)
    second = _execution(manager, tool.name, path, key="two", call_id="c2")
    await asyncio.sleep(0)

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    result = await asyncio.wait_for(second, 5)
    assert result.success
    assert tool.log == [
        "start:one", "cancel:one", "start:two", "end:two",
    ]


@pytest.mark.asyncio
async def test_shell_complete_lock_paths_allow_disjoint_targets(tmp_path):
    shell = Shell()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    first = resolve_lock_paths(
        shell.get_lock_paths(
            command="touch a.txt", working_dir=str(workspace),
        ),
    )
    second = resolve_lock_paths(
        shell.get_lock_paths(
            command="touch b.txt", working_dir=str(workspace),
        ),
    )
    assert first is not None
    assert second is not None
    assert first != second

    table = PathLockTable()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    holder = asyncio.create_task(
        _hold(
            table, list(first), "first", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.wait_for(_hold(table, list(second), "second", log), 5)
    assert "enter:second" in log
    release.set()
    await asyncio.wait_for(holder, 5)

    incomplete = resolve_lock_paths(
        shell.get_lock_paths(
            command="rm *.txt", working_dir=str(workspace),
        ),
    )
    assert incomplete is not None
    assert workspace.resolve() in incomplete

    dynamic = shell.get_lock_paths(
        command="touch $FILE", working_dir=str(workspace),
    )
    assert dynamic is None

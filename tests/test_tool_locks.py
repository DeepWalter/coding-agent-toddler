"""Per-path mutation locks — overlapping mutations serialize."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from toddler.agent.state import AgentState
from toddler.tools.base import BaseTool, CallAnalysis, ToolCall, ToolResult
from toddler.tools.builtin.files import WriteFile
from toddler.tools.builtin.shell import Shell
from toddler.tools.locks import (
    LockRequest,
    PathLockTable,
    resolve_lock_request,
)
from toddler.tools.manager import ToolDecision, ToolManager
from toddler.tools.policy import ActionType, Decision, Permission, RiskLevel
from toddler.tools.reach import PathReach
from toddler.tools.registry import ToolRegistry

# ---------------------------------------------------------------------------
# Path lock table
# ---------------------------------------------------------------------------


async def _hold(
    table: PathLockTable,
    request: LockRequest | list[Path] | None,
    label: str,
    log: list[str],
    *,
    entered: asyncio.Event | None = None,
    release: asyncio.Event | None = None,
) -> None:
    """Reserve *request*, logging enter/exit around an optional gate.

    A raw path list reserves its paths as writes; ``None`` reserves
    exclusively.
    """
    if request is None:
        request = LockRequest(exclusive=True)
    elif not isinstance(request, LockRequest):
        request = LockRequest(writes=tuple(request))
    async with table.acquire(request):
        log.append(f"enter:{label}")
        if entered is not None:
            entered.set()
        if release is not None:
            await release.wait()
        log.append(f"exit:{label}")


def test_resolve_lock_request_canonicalizes_aliases(tmp_path, monkeypatch):
    target = tmp_path / "real.txt"
    target.write_text("x", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    monkeypatch.chdir(tmp_path)
    write = Permission(ActionType.WRITE, RiskLevel.MUTATING)
    read = Permission(ActionType.READ, RiskLevel.SAFE)

    request = resolve_lock_request(write, PathReach(write=(target,)))
    assert request.writes == (target.resolve(),)
    request = resolve_lock_request(write, PathReach(write=(link,)))
    assert request.writes == (target.resolve(),)
    request = resolve_lock_request(write, PathReach(write=(Path("real.txt"),)))
    assert request.writes == (target.resolve(),)

    assert resolve_lock_request(read, PathReach()).empty

    dynamic = resolve_lock_request(
        write, PathReach(unresolved_write=("$FILE",)),
    )
    assert dynamic.exclusive is True
    unplaceable = resolve_lock_request(
        write, PathReach(write=(Path("~nosuchuser/file"),)),
    )
    assert unplaceable.exclusive is True
    read_dynamic = resolve_lock_request(
        read, PathReach(unresolved_read=("$FILE",)),
    )
    assert read_dynamic.read_any is True
    assert read_dynamic.exclusive is False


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

    # The blocked multi-path request holds nothing: a disjoint path still
    # proceeds, while an overlapping request queues behind it.
    third_path = (tmp_path / "c.txt").resolve()
    await asyncio.wait_for(_hold(table, [third_path], "c", log), 5)
    assert log == ["enter:b", "enter:c", "exit:c"]

    overlapping = asyncio.create_task(
        _hold(table, [first_path], "a", log),
    )
    await asyncio.sleep(0)
    assert "enter:a" not in log

    blocker_release.set()
    await asyncio.wait_for(
        asyncio.gather(blocker, multi, overlapping), 5,
    )
    assert log[-4:] == [
        "enter:multi", "exit:multi", "enter:a", "exit:a",
    ]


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
        async with table.acquire(LockRequest(writes=(path,))):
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

    def analyze_call(self, **kwargs):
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
async def test_manager_read_waits_for_a_writer(tmp_path):
    writer = _PathTool()
    reader = _ReadPathTool()
    manager = _manager(writer, reader)
    path = tmp_path / "shared.txt"
    write_release = writer.release(path)
    reader.release(path).set()
    write_task = _execution(manager, writer.name, path, key="write")
    await asyncio.wait_for(writer.entered(path).wait(), 5)

    read_task = _execution(
        manager, reader.name, path, key="read",
        permission=Permission(ActionType.READ, RiskLevel.SAFE),
    )
    await asyncio.sleep(0)
    assert reader.log == []
    assert not read_task.done()

    write_release.set()
    results = await asyncio.wait_for(
        asyncio.gather(write_task, read_task), 5,
    )
    assert all(result.success for result in results)
    assert reader.log == ["start:read", "end:read"]


@pytest.mark.asyncio
async def test_manager_readers_share_the_path(tmp_path):
    reader = _ReadPathTool()
    other_reader = _ReadPathTool()
    other_reader.name = "path_read_2"
    manager = _manager(reader, other_reader)
    path = tmp_path / "shared.txt"
    first_release = reader.release(path)
    second_release = other_reader.release(path)
    first = _execution(
        manager, reader.name, path, key="read",
        permission=Permission(ActionType.READ, RiskLevel.SAFE),
    )
    await asyncio.wait_for(reader.entered(path).wait(), 5)
    second = _execution(
        manager, other_reader.name, path, key="read2",
        permission=Permission(ActionType.READ, RiskLevel.SAFE),
    )
    await asyncio.wait_for(other_reader.entered(path).wait(), 5)
    assert reader.log == ["start:read"]
    assert other_reader.log == ["start:read2"]

    first_release.set()
    second_release.set()
    results = await asyncio.wait_for(
        asyncio.gather(first, second), 5,
    )
    assert all(result.success for result in results)


@pytest.mark.asyncio
async def test_manager_writer_waits_for_readers(tmp_path):
    reader = _ReadPathTool()
    writer = _PathTool()
    manager = _manager(reader, writer)
    path = tmp_path / "shared.txt"
    read_release = reader.release(path)
    writer.release(path).set()
    read_task = _execution(
        manager, reader.name, path, key="read",
        permission=Permission(ActionType.READ, RiskLevel.SAFE),
    )
    await asyncio.wait_for(reader.entered(path).wait(), 5)

    write_task = _execution(
        manager, writer.name, path, key="write",
        permission=Permission(ActionType.WRITE, RiskLevel.MUTATING),
    )
    await asyncio.sleep(0)
    assert writer.log == []
    assert not write_task.done()

    read_release.set()
    results = await asyncio.wait_for(
        asyncio.gather(read_task, write_task), 5,
    )
    assert all(result.success for result in results)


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


def _shell_request(shell: Shell, command: str, workspace: Path):
    analysis = shell.analyze_call(
        command=command, working_dir=str(workspace),
    )
    return resolve_lock_request(analysis.permission, analysis.reach)


@pytest.mark.asyncio
async def test_shell_complete_lock_requests_allow_disjoint_targets(tmp_path):
    shell = Shell()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    first = _shell_request(shell, "touch a.txt", workspace)
    second = _shell_request(shell, "touch b.txt", workspace)
    assert first != second

    table = PathLockTable()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    holder = asyncio.create_task(
        _hold(
            table, first, "first", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.wait_for(_hold(table, second, "second", log), 5)
    assert "enter:second" in log
    release.set()
    await asyncio.wait_for(holder, 5)

    incomplete = _shell_request(shell, "rm *.txt", workspace)
    assert workspace.resolve() in incomplete.writes

    dynamic = _shell_request(shell, "touch $FILE", workspace)
    assert dynamic.exclusive is True


@pytest.mark.asyncio
async def test_table_unknown_read_shares_reads_and_blocks_writes(tmp_path):
    table = PathLockTable()
    first_path = (tmp_path / "a.txt").resolve()
    second_path = (tmp_path / "b.txt").resolve()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    reader = asyncio.create_task(
        _hold(
            table, LockRequest(read_any=True), "reader", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)

    await asyncio.wait_for(
        _hold(
            table, LockRequest(reads=(first_path,)), "other_read", log,
        ),
        5,
    )
    assert log == ["enter:reader", "enter:other_read", "exit:other_read"]

    writer = asyncio.create_task(
        _hold(
            table, LockRequest(writes=(second_path,)), "writer", log,
        ),
    )
    await asyncio.sleep(0)
    assert "enter:writer" not in log

    release.set()
    await asyncio.wait_for(asyncio.gather(reader, writer), 5)
    assert log[-2:] == ["enter:writer", "exit:writer"]


@pytest.mark.asyncio
async def test_table_reader_and_writer_conflict_only_on_overlap(tmp_path):
    table = PathLockTable()
    first_path = (tmp_path / "a.txt").resolve()
    second_path = (tmp_path / "b.txt").resolve()
    log: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    reader = asyncio.create_task(
        _hold(
            table, LockRequest(reads=(first_path,)), "reader", log,
            entered=entered, release=release,
        ),
    )
    await asyncio.wait_for(entered.wait(), 5)

    await asyncio.wait_for(
        _hold(
            table, LockRequest(writes=(second_path,)), "disjoint", log,
        ),
        5,
    )
    writer = asyncio.create_task(
        _hold(
            table, LockRequest(writes=(first_path,)), "writer", log,
        ),
    )
    await asyncio.sleep(0)
    assert "enter:writer" not in log
    release.set()
    await asyncio.wait_for(asyncio.gather(reader, writer), 5)
    assert log[-2:] == ["enter:writer", "exit:writer"]


def test_resolve_lock_request_new_file_write_is_a_write(tmp_path):
    path = tmp_path / "new.txt"
    analysis = WriteFile().analyze_call(
        file_path=str(path), content="x",
    )
    assert analysis.permission == Permission(
        ActionType.WRITE, RiskLevel.SAFE,
    )
    request = resolve_lock_request(analysis.permission, analysis.reach)
    assert request.writes == (path.resolve(),)
    assert request.reads == ()


class _ReachTool(BaseTool):
    """An event-gated tool whose call declares read and write reach."""

    name = "reach_tool"
    description = "Event-gated reach tool"
    parameters = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "reads": {"type": "array", "items": {"type": "string"}},
            "writes": {"type": "array", "items": {"type": "string"}},
        },
    }
    permission = Permission(ActionType.EXECUTE, RiskLevel.MUTATING)

    def __init__(self) -> None:
        self._entered: dict[str, asyncio.Event] = {}
        self._release: dict[str, asyncio.Event] = {}
        self.log: list[str] = []

    def entered(self, key: str) -> asyncio.Event:
        return self._entered.setdefault(key, asyncio.Event())

    def release(self, key: str) -> asyncio.Event:
        return self._release.setdefault(key, asyncio.Event())

    def analyze_call(self, **kwargs) -> CallAnalysis:
        return CallAnalysis(
            permission=self.permission,
            reach=PathReach(
                read=tuple(Path(p) for p in kwargs.get("reads") or ()),
                write=tuple(Path(p) for p in kwargs.get("writes") or ()),
            ),
        )

    async def execute(
        self,
        key: str = "call",
        reads=None,  # noqa: ARG002
        writes=None,  # noqa: ARG002
        *,
        agent_state: AgentState | None = None,  # noqa: ARG002
    ) -> ToolResult:
        self.log.append(f"start:{key}")
        self.entered(key).set()
        try:
            await self.release(key).wait()
        except asyncio.CancelledError:
            self.log.append(f"cancel:{key}")
            raise
        self.log.append(f"end:{key}")
        return ToolResult(self.name, True, key)


def _reach_execution(
    manager: ToolManager,
    tool: _ReachTool,
    key: str,
    reads: list[Path],
    writes: list[Path],
) -> asyncio.Task[ToolResult]:
    params = {
        "key": key,
        "reads": [str(path) for path in reads],
        "writes": [str(path) for path in writes],
    }
    call = ToolCall(key, tool.name, params)
    analysis = tool.analyze_call(**params)
    decision = ToolDecision(
        analysis.permission, Decision.ALLOW, analysis=analysis,
    )
    return asyncio.create_task(
        manager.execute(call, state=AgentState(), decision=decision),
    )


@pytest.mark.asyncio
async def test_manager_shared_readers_run_together_writer_waits_for_all(
    tmp_path,
):
    tool = _ReachTool()
    manager = _manager(tool)
    a, b, c = (tmp_path / name for name in ("a.txt", "b.txt", "c.txt"))
    d, e = tmp_path / "d.txt", tmp_path / "e.txt"

    first = _reach_execution(manager, tool, "c1", [a, b], [d])
    await asyncio.wait_for(tool.entered("c1").wait(), 5)
    second = _reach_execution(manager, tool, "c2", [a, c], [e])
    await asyncio.wait_for(tool.entered("c2").wait(), 5)
    assert tool.log == ["start:c1", "start:c2"]

    third = _reach_execution(manager, tool, "c3", [], [b, c])
    await asyncio.sleep(0)
    assert tool.log == ["start:c1", "start:c2"]

    tool.release("c1").set()
    await asyncio.sleep(0)
    assert "start:c3" not in tool.log

    tool.release("c2").set()
    await asyncio.wait_for(tool.entered("c3").wait(), 5)
    tool.release("c3").set()
    results = await asyncio.wait_for(
        asyncio.gather(first, second, third), 5,
    )
    assert all(result.success for result in results)
    assert tool.log[-2:] == ["start:c3", "end:c3"]

@pytest.mark.asyncio
async def test_table_new_reader_waits_behind_queued_writer(tmp_path):
    table = PathLockTable()
    path = (tmp_path / "a.txt").resolve()
    log: list[str] = []
    holder_entered = asyncio.Event()
    holder_release = asyncio.Event()
    writer_entered = asyncio.Event()
    writer_release = asyncio.Event()
    late_entered = asyncio.Event()
    late_release = asyncio.Event()

    holder = asyncio.create_task(_hold(
        table, LockRequest(reads=(path,)), "holder", log,
        entered=holder_entered, release=holder_release,
    ))
    await asyncio.wait_for(holder_entered.wait(), 5)
    writer = asyncio.create_task(_hold(
        table, LockRequest(writes=(path,)), "writer", log,
        entered=writer_entered, release=writer_release,
    ))
    await asyncio.sleep(0)
    late = asyncio.create_task(_hold(
        table, LockRequest(reads=(path,)), "late", log,
        entered=late_entered, release=late_release,
    ))
    await asyncio.sleep(0)
    assert log == ["enter:holder"]

    holder_release.set()
    await asyncio.wait_for(writer_entered.wait(), 5)
    assert log == ["enter:holder", "exit:holder", "enter:writer"]
    assert not late_entered.is_set()

    writer_release.set()
    await asyncio.wait_for(late_entered.wait(), 5)
    late_release.set()
    await asyncio.wait_for(
        asyncio.gather(holder, writer, late), 5,
    )
    assert log == [
        "enter:holder", "exit:holder",
        "enter:writer", "exit:writer",
        "enter:late", "exit:late",
    ]


@pytest.mark.asyncio
async def test_table_disjoint_reader_skips_past_queued_writer(tmp_path):
    table = PathLockTable()
    first_path = (tmp_path / "a.txt").resolve()
    second_path = (tmp_path / "b.txt").resolve()
    log: list[str] = []
    holder_entered = asyncio.Event()
    holder_release = asyncio.Event()
    writer_entered = asyncio.Event()
    writer_release = asyncio.Event()

    holder = asyncio.create_task(_hold(
        table, LockRequest(reads=(first_path,)), "holder", log,
        entered=holder_entered, release=holder_release,
    ))
    await asyncio.wait_for(holder_entered.wait(), 5)
    writer = asyncio.create_task(_hold(
        table, LockRequest(writes=(first_path,)), "writer", log,
        entered=writer_entered, release=writer_release,
    ))
    await asyncio.sleep(0)

    await asyncio.wait_for(
        _hold(
            table, LockRequest(reads=(second_path,)), "other", log,
        ),
        5,
    )
    assert not writer_entered.is_set()
    assert log == ["enter:holder", "enter:other", "exit:other"]

    holder_release.set()
    await asyncio.wait_for(writer_entered.wait(), 5)
    writer_release.set()
    await asyncio.wait_for(asyncio.gather(holder, writer), 5)


@pytest.mark.asyncio
async def test_table_cancelled_waiter_unblocks_later_conflicting(
    tmp_path,
):
    table = PathLockTable()
    first_path = (tmp_path / "a.txt").resolve()
    second_path = (tmp_path / "c.txt").resolve()
    log: list[str] = []
    holder_entered = asyncio.Event()
    holder_release = asyncio.Event()
    late_entered = asyncio.Event()
    late_release = asyncio.Event()

    holder = asyncio.create_task(_hold(
        table, LockRequest(reads=(second_path,)), "holder", log,
        entered=holder_entered, release=holder_release,
    ))
    await asyncio.wait_for(holder_entered.wait(), 5)
    writer = asyncio.create_task(_hold(
        table,
        LockRequest(writes=(first_path, second_path)),
        "writer", log,
    ))
    await asyncio.sleep(0)
    late = asyncio.create_task(_hold(
        table, LockRequest(reads=(first_path,)), "late", log,
        entered=late_entered, release=late_release,
    ))
    await asyncio.sleep(0)
    assert log == ["enter:holder"]

    writer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await writer
    await asyncio.wait_for(late_entered.wait(), 5)
    assert log == ["enter:holder", "enter:late"]

    late_release.set()
    holder_release.set()
    await asyncio.wait_for(asyncio.gather(holder, late), 5)


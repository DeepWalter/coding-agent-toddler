# Non-blocking Tool Calls (Run in Background)

## Context

An assistant message may carry several `tool_use` blocks.  Today
`AgentLoop._execute_tool_calls` runs them strictly in order and awaits each
to completion before starting the next
(`toddler/agent/loop.py:521`).  That makes a slow read, search, or shell
command block every call behind it in the same message.

This plan makes calls within one assistant message non-blocking on demand.
The web UI adds a **Run in background** action to a running tool card.  When
clicked, the call keeps running as its own `asyncio.Task`, the loop moves to
the next call in the message, and the call's real result is still collected
before the next LLM request.

The scope is deliberately **within one assistant message**:

- No synthetic `tool_result` is invented.  Every `tool_call_id` the assistant
  emitted is answered with its real result before the next LLM request, so
  the provider contract, message model, storage, and transcript replay are
  unchanged.
- A backgrounded call does not outlive its turn.  If the turn is cancelled,
  its task is cancelled too.
- Default behavior is unchanged.  Calls remain sequential unless the user
  detaches a running call; there is no automatic parallelization policy.
- If a backgrounded call is the last call in the message, the loop still
  waits for it before the next LLM request.  That is the expected limit of
  the scope.

## Key design decisions

**1. One task per call, a detach signal, and a join at message end.**

The loop keeps walking calls in input order and prepares/gates each one
exactly as today.  Once a call is cleared to execute, it runs in an
`asyncio.Task` and the loop waits on the task racing a per-`tool_id` detach
event:

- task wins → record the real result, emit `ToolCallEnd`, move on;
- detach wins → leave the task running in a pending set, emit
  `ToolBackgrounded`, move on to the next call;
- if an already-backgrounded task finishes while the loop is waiting for the
  current call or a later pause, emit its `ToolCallEnd` immediately.

After the last call is processed, the loop joins every pending task, builds
the tool-result blocks in **original input order**, and returns to the LLM
call.  Results and effects are stored in indexed slots, not appended as they
finish, so history stays byte-identical to a sequential run.

**2. Detaching is only allowed once execution has started.**

The button is hidden while a call is waiting at the approval/question gate,
and the backend rejects `background_tool_call(tool_id)` unless the call is
currently executing (for a `PausedCall`, its pause is settled, granted, and
not declined).  The loop prepares one call at a time, so the manager's single
`_pause` channel remains unchanged.  A backgrounded task may keep running
while the loop opens the gate for the next call.

**3. State-mutating control tools and fast local mutators are not
backgroundable.**

`BaseTool` gains `backgroundable: bool = True`.  Tools that mutate
`AgentState` or perform fast local mutations set it to `False`:

- `EnterPlanModeTool` (`toddler/tools/builtin/plan.py:100`)
- `ProposePlanTool` (`toddler/tools/builtin/plan.py:158`)
- `TodoWriteTool` (`toddler/tools/builtin/todo.py:219`)
- `WriteFile` and `EditFile` (`toddler/tools/builtin/files.py`)
- `GitCommit` and `GitBranch` (`toddler/tools/builtin/git.py`)

Pure-interaction tools (`QuestionTool` / `ask_user`) stay backgroundable:
while paused it cannot be detached anyway (decision 2), and after approval
its execution is immediate.  The file and git mutators have no async tail
to background, and concurrent mutations to one path/repo would race without
locking.  `Shell` and read-only tools stay backgroundable; backgrounded
shell commands can still race on file output, which is the consequence of
the user's own action.

**4. Failures and cancellation keep today's semantics.**

Tool exceptions already become failed `ToolResult`s inside the executor, so
a background task always resolves to a `(ToolResult, CallEffect)` pair.

- **Turn cancellation** (`asyncio.CancelledError`): cancel outstanding call
  tasks; harvest results from tasks that already completed into
  `tool_result_blocks` in input order; leave genuinely unfinished calls for
  the existing cancel repair (`ContextManager.mark_turn_cancelled`, called by
  `SessionManager.cancel_turn`).
- **Paused call declined:** preserve the existing `AgentCancelled` path.
  Also cancel outstanding background tasks; completed tasks keep their real
  results, while in-flight and unstarted calls get the existing "Not
  executed: the user cancelled the turn." result so every `tool_call_id` is
  answered for the next turn.

**5. Events and UI state.**

`ToolCallStart` carries `backgroundable` so the browser knows whether to
offer the action for this call.  A new `ToolBackgrounded` event (web frame
`tool_backgrounded`) marks the card as running in the background.  The
existing `ToolCallEnd` settles it normally when the task eventually finishes.
No CLI change is needed; the CLI's event loop ignores the new event and hidden
tools never get cards.

## Phase 1 — Tool declaration and loop scheduler ✅

### `toddler/tools/base.py` and control tools

- Add `backgroundable: bool = True` beside the other `BaseTool` class
  declarations (`visible`, `available_modes`, `permission`).
- Override `backgroundable = False` on `TodoWriteTool`, `EnterPlanModeTool`,
  `ProposePlanTool`, `WriteFile`, `EditFile`, `GitCommit`, and `GitBranch`.
- Document the attribute in the `BaseTool` docstring.

### `toddler/agent/events.py`

- Add:

  ```python
  @dataclass
  class ToolBackgrounded(AgentEvent):
      tool_id: str
      tool_name: str
  ```

- Add `backgroundable: bool = True` to `ToolCallStart` so existing
  constructions remain valid.

### `toddler/agent/loop.py`

Rework `_execute_tool_calls` and add the public detach API beside
`answer_tool_call` (`toddler/agent/loop.py:451`):

- Introduce an internal `_RunningCall` handle per active call: input index,
  `ToolCall`, `PreparedCall`, `asyncio.Task`, detach `asyncio.Event`,
  `backgroundable`, and a `backgrounded` flag.
- Maintain a per-batch registry `tool_id → _RunningCall` for
  `background_tool_call(tool_id) -> bool`.  The method sets the call's detach
  event and returns `True` only when the call is currently executing, is not
  paused, is not already backgrounded, and its tool is backgroundable.
  Otherwise it returns `False` (stale, unknown, paused, finished, or
  non-backgroundable call).  Clear the registry when the batch ends.
- For each call in order:
  1. Resolve the tool's `backgroundable` flag and emit `ToolCallStart`.
  2. Prepare the call as today; emit `AgentPaused` for a `PausedCall`.
  3. Immediate results (unavailable/invalid calls) are handled inline exactly
     as today.
  4. Start `ToolManager.finish_call` in an `asyncio.Task`, register the
     handle, and wait with `asyncio.wait(..., FIRST_COMPLETED)` over the
     current task, its detach waiter, and any running background tasks.
     - Completed background tasks are finalized (result/effect recorded,
       `ToolCallEnd` emitted) while waiting.
     - If the current task completes first, finalize it and continue to the
       next call.
     - If its detach event wins (and the task is not already done), mark it
       backgrounded, move it to the pending set, emit `ToolBackgrounded`, and
       continue.
- At the end of the call list, drain the pending set, emitting
  `ToolCallEnd`/`TodoUpdate` as each task completes.  Store result blocks and
  effects in index slots; only at the end extend `tool_result_blocks` (and
  `batch.effects`) in input order.  The LLM sees the same ordered history as
  a sequential run.
- Preserve `TodoUpdate` emission for control tools: they run in the normal
  inline path and are never backgrounded.
- Add the cancellation/decline handling described in decision 4, including
  cancelling pending tasks in a `finally` so no background task outlives the
  message or turn.

`ToolManager` itself needs no interface change: concurrent background tasks
are all `DirectCall` or post-gate executions that only call the stateless
permission/execution paths, and the pause channel remains touched by one
call at a time.

## Phase 2 — Web protocol and tool-card button ✅

### `toddler/web/events.py`

- Serialize `ToolBackgrounded` as
  `{"type": "tool_backgrounded", "tool_id": ..., "tool_name": ...}`.
- Include `"backgroundable": event.backgroundable` in the
  `tool_call_start` frame.

### `toddler/web/ws.py`

- Add `_cmd_background_tool`: read `tool_id`, call
  `state.session_mgr.agent.background_tool_call(tool_id)`, and reply with the
  normal `ack` frame (`{"cmd": "background_tool", "accepted": ...}`).
- Register `"background_tool"` in `_COMMANDS` (`toddler/web/ws.py:501`).
- No busy-lock is needed: this is a live control signal like
  `answer_tool` and mutates no session state.

### `website/src/types.ts`

- Add `{ cmd: 'background_tool'; tool_id: string }` to `Command`.
- Add the `tool_backgrounded` frame variant.
- Add `backgroundable: boolean` to the `tool_call_start` frame.
- Add `backgroundable: boolean` and `backgrounded: boolean` to the tool
  block, with defaults of `false` for frames that do not carry them
  (`tool_use_start`, replay).

### `website/src/composables/useConsole.ts`

- On `tool_call_start`, copy `action.backgroundable` onto the block.
- On `tool_backgrounded`, find the open tool block by `tool_id` and set
  `backgrounded = true`; on `tool_call_end`, set `open = false` as today.
- Add `backgroundTool(toolId)` calling
  `send({ cmd: 'background_tool', tool_id: toolId })` and expose it from the
  composable.

### `website/src/components/ConsolePaneToolCard.vue` / wiring

- Emit a `background` event from the card; show a **Run in background**
  button just outside the card box at its bottom left only when:
  - `block.open && block.backgroundable && !block.backgrounded`, and
  - the card is not waiting at a pause (`state.paused?.tool_id !== tool_id`).
- After `backgrounded`, show a small "in background" tag at the same spot
  instead of the button; the row spinner keeps running until `ToolCallEnd`.
- Forward the event through `ConsolePane.vue` and `App.vue` to
  `useConsole.backgroundTool` (mirroring how `open-file` / `answerTool` are
  wired).
- Add minimal styles for the button/tag in
  `website/src/assets/styles/components/console-pane-tool-card.css`; no new
  layout structure.

## Phase 3 — Tests ✅

### `tests/test_background_tool_calls.py`

Use event-handshake fake tools (no sleeps), following the `AgentLoop` fixture
pattern in `tests/test_agent_loop.py`:

- **Default sequential behavior**: a two-call message without a detach leaves
  the second tool unstarted until the first completes.
- **Background unblocks the next call**: first tool blocks on an event; call
  `loop.background_tool_call("c1")`; assert the second tool starts and
  completes while the first is still blocked; release the first; assert both
  `ToolCallEnd`s, the `ToolBackgrounded` event, and the next LLM request's
  complete tool message blocks are in original input order.
- **Background completion while later call runs**: backgrounded task finishes
  while the second call is still executing; its `ToolCallEnd` is emitted
  without waiting for the second.
- **Pause interaction**: detach is rejected while a call is paused;
  after approval, the call can be backgrounded; the loop can open the next
  call's pause while the backgrounded task runs.
- **Eligibility**: `AgentState`-mutating control tools (`enter_plan_mode`,
  `todo_write`, `propose_plan`), file mutators (`write_file`, `edit_file`),
  git mutators (`git_commit`, `git_branch`), unknown ids, stale ids, and
  already-settled calls return `False` from `background_tool_call`.
  `ToolCallStart` carries the right `backgroundable` value.
- **Result ordering**: unequal completion order still produces tool result
  blocks in input order, with correct ids/content and effects.
- **Cancel mid-background**: cancel the turn task while background tasks run
  → no hang, tasks cancelled, completed results preserved, existing cancel
  repair answers the rest.
- **Decline pause while a background call runs**: earlier background task is
  cancelled (or kept as completed if it already finished), remaining calls
  are answered as skipped, and every tool call id has a result.

### Web tests

- `tests/test_web_events.py`: `ToolBackgrounded` serialization and
  `backgroundable` in `tool_call_start`.
- `tests/test_web_ws.py`: `background_tool` command ack (accepted/rejected)
  and `tool_backgrounded` broadcast ordering.
- Existing loop/manager/renderer tests must pass unchanged; sequential event
  order and result history are identical when no detach occurs.

## Phase 4 — Per-path mutation locks ✅

This closes the remaining TODO.  Even with fast file and git mutators
opting out of backgrounding, two mutating calls can still execute at the
same time: for example a backgrounded `shell` command plus a later
`write_file`, or two backgrounded `shell` commands.  Without locking they
can race on the same file and last-writer-wins.

### Design decisions

**1. Lock at execution time, around the checkpoint and tool body.**

- `ToolManager` owns a session-scoped `PathLockTable`.  The lock lives at
  the manager boundary, not in the loop, so every execution path — normal,
  backgrounded, or direct `ToolManager.execute` — is covered, and the
  loop/event protocol does not change.
- In `ToolManager.execute`, after the availability check and only for a
  call whose `decision.mutating` is true, acquire the call's path locks
  before `self._executor.execute(...)` and release after it returns.  The
  pre-execution checkpoint is therefore inside the lock too, so a snapshot
  cannot race a concurrent write.
- `decision.mutating` means `Permission.WRITE`, `Permission.SHELL_DANGEROUS`,
  or `permission is None` (classification failed; the manager already treats
  that as mutating).  Calls refused, unavailable, invalid, denied, given
  feedback, or declined never reach execution and take no lock.
- Paused calls hold no lock while waiting for the user.  After approval the
  lock wait happens inside the call's task, so the call is still
  backgroundable and cancellable while queued.
- Non-mutating calls never lock or wait.

**2. A path covers its subtree, and reservations are atomic.**

- Resolve every path with `Path(path).expanduser().resolve()` (the same
  canonical form the tools open), so symlink aliases and `..` spellings
  collapse to one key.  Relative paths resolve against the process working
  directory, matching the tools' own path handling.
- Two reservations overlap when one path equals the other or is an ancestor
  of the other.  File paths in the same directory are disjoint; a directory
  path (a git repo root, a shell working directory) covers all descendants.
- A call with several paths waits until none of its paths overlaps any
  active reservation, then reserves all paths at once.  It holds nothing
  while waiting, so two multi-path calls cannot deadlock or partially block
  each other, and cancellation while waiting leaves no entry behind.
- Behaviour is **wait/serialize**, not reject.  An approved call eventually
  runs with existing result/error semantics; the user can still cancel a
  queued call or background it.  Release is synchronous in `finally`, so a
  tool exception or task cancellation always wakes the next waiter and
  never leaks a reservation.

**3. Lock paths come from `get_scope_paths()`, with an exclusive fallback.**

- For a mutating tool, the manager calls the existing
  `tool.get_scope_paths(**call.parameters)` — the same paths the permission
  gate already classified — and resolves them for the lock table.  No new
  per-tool declarations or registry changes are required.
- An unknown tool never executes, so it takes no lock.
- A mutating call whose paths cannot be resolved (`get_scope_paths` raises,
  a path still carries the shell's `EXPANSION_MARK`, or resolution fails),
  or that reports no paths at all, takes an **exclusive** reservation that
  conflicts with every other mutation.  Treating unknown reach as global is
  the safe direction.
- Resolved paths outside the workspace are locked too; the permission gate
  has already decided whether the call may run there.

**4. Shell's working directory is part of its lock scope.**

`Shell.get_scope_paths()` returns `[cwd, *scanned_paths]`.  Treating the
working directory as a directory lock means a mutating shell reserves its
working-directory subtree plus any external paths named by its scan.  This
is deliberately conservative for opaque commands such as scripts: a
backgrounded mutating shell conflicts with every mutating call under that
directory and with another mutating shell in the same working directory.
Calls in disjoint working directories, and disjoint explicit file paths,
still run in parallel.  Non-mutating `SHELL_SAFE` calls take no lock.

Trade-off to accept explicitly: two approved mutating shell commands in the
same working directory serialize.  With the current shell classifier that
includes the dummy `shell2` `sleep ...; echo ...` commands, because `sleep`
is not in the safe-command set and the command is classified
`SHELL_DANGEROUS`.  Classifying `sleep`/other read-only shell commands as
non-mutating is a separate shell-classification change, not part of this
phase.

### `toddler/tools/locks.py`

Add `PathLockTable` (plus any small path-resolution helper) as an internal
tools module, with `__all__` at the top after imports:

- Holds active reservations: an owner token mapped to a tuple of resolved
  paths, or an exclusive/wildcard marker.
- Exposes an async context manager `acquire(paths, *, exclusive=False)`.
  Wait until the requested paths overlap no active reservation, then record
  the reservation synchronously.  Release synchronously in `finally` and
  wake all waiters; waiters re-check from the top, so a wake-up does not
  grant a lock to a call whose paths still conflict.
- No persistent per-path lock objects are kept, so there is no lock cache
  to leak; the table only holds active reservations and waiters.
- The table is used from one asyncio event loop (the session's loop), like
  the rest of `ToolManager`.  It does not coordinate separate processes.

### `toddler/tools/manager.py` and `toddler/tools/base.py`

- `ToolManager.__init__` creates `self._locks = PathLockTable()`.
- In `ToolManager.execute`, resolve the tool after the availability check.
  If the tool exists and `decision.mutating` is true, compute its lock paths
  (`None` for the exclusive fallback) and wrap
  `self._executor.execute(...)` in `self._locks.acquire(...)`.  Otherwise
  call the executor directly, unchanged.
- Update the `ToolManager.execute` docstring and
  `BaseTool.get_scope_paths` docstring to say that mutating executions use
  these paths as lock targets and that a directory path covers its subtree.
- No changes are needed in `ToolExecutor`, `AgentLoop`, events, the web
  protocol, or the frontend.  A call waiting on a lock is simply still
  running on its card; it can be backgrounded or cancelled normally.

### Tests

Add `tests/test_tool_locks.py` for the table and manager integration:

- **Overlap rules**: same path waits; ancestor directory conflicts with a
  descendant file; sibling files are disjoint; symlink aliases resolve to the
  same key; an exclusive reservation conflicts with everything.
- **Atomic multi-path**: a call requesting `[a, b]` blocked on `b` does not
  hold `a`, so another call for `a` can proceed until the first reserves
  both.
- **Release and cancellation**: holder exception/cancellation releases the
  reservation and wakes a waiter; a waiter cancelled before acquiring leaves
  no reservation; a later call then acquires normally.
- **Manager integration** with event-gated async mutating tools declaring
  `path_params=("file_path",)`: same path serializes including the checkpoint
  callback; disjoint paths overlap; a repo-directory path conflicts with a
  child file; a non-mutating read on the same path does not wait; unknown or
  unresolvable paths fall back to the exclusive lock.
- **Loop integration** in `tests/test_background_tool_calls.py`: a
  backgrounded mutating path tool holds its path, the next call on the same
  path waits until release, and a call on a disjoint path starts immediately;
  cancelling the turn releases the waiting/holding tasks without a hang and
  results stay in input order.
- Existing loop/manager/web tests must pass unchanged; the web background
  test's `echo second` is `SHELL_SAFE`, so it does not take a mutation lock.

## Out of scope

- Cross-turn background tasks, synthetic tool results, completion
  notifications, output streaming, and kill controls.
- Automatic backgrounding/parallelization of safe calls (a later feature can
  reuse the same task map with barrier rules).
- Background tasks surviving `cancel_turn`, session switches, or server
  restart.
- Multiple simultaneous approval prompts; the single pause channel stays.
- CLI command or CLI card button.
- Reconnect snapshots of live background state (existing live-turn reconnect
  behavior is unchanged).
- Cross-process locks between separate Toddler processes sharing a
  workspace.
- Lock-wait status events or UI (queued/running distinction).

## Risks

- **Residual racing mutations**: Phase 4 serializes overlapping mutating
  calls in-process when their paths resolve from `get_scope_paths()`.
  Separate Toddler processes are not coordinated, and an opaque shell
  command can still mutate a path outside its scanned paths and working
  directory.  A shell mutation classified `SHELL_SAFE` bypasses the lock
  entirely (next bullet).
- **Shell mutations outside the classifier**: `SHELL_SAFE` shell commands
  can still mutate (for example a simple redirection is classified safe by
  today's classifier) and therefore take no lock.  Fixing shell mutation
  classification is separate from this plan.
- **Cancellation cleanup**: detached tasks and lock waiters/holders must be
  cancelled or released on generator close, turn cancellation, and pause
  decline; tests cover those paths.
- **Event ordering**: background tasks may finish out of input order, and
  waiting on a lock can reorder completion as well; result blocks stay
  index-ordered and both UIs key cards by `tool_id`.
- **Synchronous tool bodies**: `read_file`, `glob`, and the file mutators do
  blocking work inside `async def`; a backgrounded call that never yields
  completes on its first scheduling turn.  Shell, git, and grep's
  subprocess path are genuinely async and can overlap.

## Verification

Python suite (from repo root, `.venv/bin/python`):

```
.venv/bin/python -m pytest \
  tests/test_tool_locks.py tests/test_background_tool_calls.py \
  tests/test_agent_loop.py tests/test_tool_manager.py \
  tests/test_web_events.py tests/test_web_ws.py tests/test_renderer.py -q
```

Frontend type-check/build:

```
cd website && npm run build
```

Manual web check: run `tod serve`, ask for a message that produces a long
running shell call plus another call; click **Run in background** on the
running card; verify the next card starts while the first keeps running, the
first card reads as backgrounded, and both results land in the transcript in
input order.  A paused card must not show the button until answered.

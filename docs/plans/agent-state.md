# AgentState

> **Landed.** The four commits below are in: `AgentMode` in
> `tools/base.py`; `AgentState` moved to `agent/state.py` and owned by
> `AgentLoop`; the session reduced to lifecycle plus manual
> interventions; `propose_plan` applying the granted gating mode inside
> `execute`.  Two details settled during implementation: the private
> tool keyword is `agent_state` (renamed from `loop_state`), and
> `process_turn(force_plan=True)` enters PLAN before `begin_turn()` so
> the first state broadcast already reads PLAN instead of flashing the
> old label first.  A later move merged the availability policy into
> `ToolManager` at `toddler/tools/manager.py`; the old
> `agent/tool_manager.py` and `agent/tool_availability.py` modules are
> gone, and the tool names the policy keys on live in the
> registration-free `tools/names.py` so importing the manager cannot
> reorder the catalog.  A cleanup also dropped the loop's
> `permission_mode` constructor argument: every agent starts EXECUTE +
> MANUAL, and a session seeds different gating through
> `set_permission_mode` before subscribing its observer.

## Context

The ToolManager refactor gave the loop one tool boundary, but the agent's
runtime state is still assembled by the session, one turn at a time:

- `SessionManager.process_turn` constructs an `AgentLoopState` from
  `SessionStateMachine.next_pending_mode`, resets the todo snapshot, and
  hands it to `AgentLoop.run(state=...)`.
- The permission manager lives on the session and is referenced by the
  state through a write-through `permission_mode` property.
- The state machine carries the cross-turn plan intent; the session
  mirrors tool-driven mode changes back into it and writes the finished
  turn's mode back at turn end.
- The session keeps a display-only todo snapshot and diffs the live list
  after every `ToolCallEnd` to emit `TodoUpdate`.
- "Approve and run automatic" is applied by the loop *after* the tool
  call, so a single logical transition can write mode and permission in
  two steps and notify the UI twice.
- Modes are plain strings (`MODE_EXECUTE` / `MODE_PLAN`).

That split exists because the state was turn-scoped. The agent should own
its runtime state so that this works without a session:

```python
agent = AgentLoop(provider, tool_manager, settings, context=ctx)
while True:
    agent.run(input())
```

The session then only supplies manual interventions (mode, permission)
and reads the agent for display/persistence.

## Decisions

- **`AgentState` is long-lived and owned by `AgentLoop`.** It is
  constructed in `AgentLoop.__init__` and lives for the loop's lifetime
  (one conversation). `run()` no longer takes a state.
- **`AgentState` tracks only runtime state**: `mode` (`AgentMode`),
  `permission_mode` (`PermissionMode`), `todos`, and `plan_entries`.
  The permission *policy* manager is not part of it.
- **The state notifies once per logical change.** `AgentState.update(
  mode=..., permission_mode=...)` applies all requested fields and then
  notifies its observers; the property setters funnel through it. No
  field-level observer lists and no notification batching.
- **`AgentMode` is a `StrEnum` in `tools/base.py`**, replacing
  `MODE_EXECUTE` / `MODE_PLAN`. Tool `available_modes` declarations use
  the enum.
- **Permission mode lives in `AgentState`; the manager is stateless
  about it.** `PermissionManager.decide(perm, scope, mode)` takes the
  mode from the caller. The manager object still lives in `ToolManager`
  (and may later carry an always-allowed tool list).
- **Tools apply their own internal-state effects inside `execute`.**
  `enter_plan_mode` calls `state.enter_plan()` (PLAN + MANUAL in one
  update); `propose_plan` applies EXECUTE and, when granted, the
  permission change in one `state.update`.
- **The gate resolves the row; the tool applies it.** The loop is the
  only layer that sees the chosen row, so it maps `APPROVE_AUTO` to
  `PermissionMode.AUTO` and injects it into the granted call as a
  private `permission_mode` argument. The tool does not interpret choice
  levels.
- **Turn-scoped values reset at the start of `run()`**: the todo list
  (emitting one empty `TodoUpdate` when the previous list was
  non-empty) and `plan_entries`. Mode and permission mode persist across
  runs — that is what makes an unapproved plan sticky.
- **The session owns lifecycle and persistence only.** It passes manual
  interventions through agent methods, reads the agent for `mode_label`,
  `agent_mode`, `todos`, and `permission_mode`, and keeps no
  `_todos_snapshot`, no `next_pending_mode`, and no plan handlers.
- **`SessionStateMachine` is lifecycle-only** (IDLE / RUNNING /
  FINISHED); `next_pending_mode` is removed.
- **Conversation switches reset the agent state.** The session drops its
  `AgentLoop`, so a new/resumed/switched conversation starts in EXECUTE
  with an empty todo list. The permission mode is seeded from the
  session's last value so gating does not silently reset.
- **The loop emits `TodoUpdate` and rewrites the plan-rejection finish.**
  Both happen where the state and the batch outcome are known.
- **One registry, one serialized tool list.** This refactor does not
  touch the registry, schemas, or availability rules; the prefix-cache
  invariant is unchanged.

Non-goals: persisting state across process restarts, the always-allowed
tool list, a session-less REPL, and changes to the pause/answer protocol.

## API

### `tools/base.py`

```python
from enum import StrEnum


class AgentMode(StrEnum):
    """The operating mode a tool call runs in."""

    EXECUTE = "execute"
    PLAN = "plan"


ALL_MODES = frozenset(AgentMode)


class BaseTool(ABC):
    available_modes: frozenset[AgentMode] = ALL_MODES

    #: Whether this tool offers a gate row that changes the turn's
    #: permission mode.  Such a tool accepts the injected
    #: ``permission_mode`` keyword and applies it in ``execute``.
    handles_permission_choice: bool = False

    async def execute(self, **kwargs) -> ToolResult: ...
```

### `agent/state.py` (moved from `agent/loop_state.py`)

```python
class AgentState:
    """The agent's long-lived runtime state."""

    def __init__(
        self,
        *,
        mode: AgentMode = AgentMode.EXECUTE,
        permission_mode: PermissionMode = PermissionMode.MANUAL,
    ) -> None: ...

    mode: AgentMode                    # property -> update(), notifies
    permission_mode: PermissionMode    # property -> update(), notifies
    todos: TodoState                   # fresh empty list; reset per run
    plan_entries: int = 0              # per run, set by the loop

    def add_observer(
        self, observer: Callable[[AgentState], None],
    ) -> None: ...

    def update(
        self, *,
        mode: AgentMode | None = None,
        permission_mode: PermissionMode | None = None,
    ) -> None:
        """Apply every changed field, then notify once."""

    def enter_plan(self) -> None:
        """PLAN + MANUAL, atomically."""

    @property
    def is_plan(self) -> bool: ...
    @property
    def has_open_todos(self) -> bool: ...
    def request_reminder(self) -> str | None: ...
```

Observers are synchronous and must not block; the session's callback only
enqueues a `session_info` broadcast.

### `tools/policy.py`

```python
class PermissionManager:
    """The gating policy.  Stateless about the mode."""

    def decide(
        self, perm: Permission, scope: FileScope, mode: PermissionMode,
    ) -> Decision: ...
```

`ToolManager` constructs one and passes `state.permission_mode` on every
decision.

### `ToolManager`

```python
async def execute_gated(
    self,
    call: ToolCall,
    *,
    state: AgentState,
    decision: ToolDecision,
    verdict: AnswerVerdict | None = None,
    answers: list[PromptAnswer] | None = None,
    questions: tuple[Question, ...] | None = None,
    declined: bool = False,
    permission_mode: PermissionMode | None = None,
) -> tuple[ToolResult, CallEffect]: ...
```

For a granted ASK, `permission_mode` (when not `None`) joins `answers` /
`parsed_questions` in the private `extra_params`; it never appears in the
schema or the stored call. Every call still receives `agent_state=state`.

### `AgentLoop`

```python
class AgentLoop:
    def __init__(
        self,
        llm_provider: BaseLLMProvider,
        tool_manager: ToolManager,
        settings: Settings,
        *,
        context: ContextManager,
    ) -> None:
        self._state = AgentState()   # EXECUTE + MANUAL

    @property
    def state(self) -> AgentState: ...
    @property
    def mode(self) -> AgentMode: ...
    @property
    def permission_mode(self) -> PermissionMode: ...
    @property
    def todos(self) -> tuple[TodoItem, ...]: ...

    def add_observer(self, cb: Callable[[AgentState], None]) -> None: ...
    def enter_plan(self) -> None: ...
    def set_mode(
        self, mode: AgentMode, *,
        permission_mode: PermissionMode | None = None,
    ) -> None: ...
    def set_permission_mode(self, mode: PermissionMode) -> None: ...

    async def run(
        self, user_input: str, *, config: TurnConfig, ...
    ) -> AsyncIterator[AgentEvent]: ...
```

`run` starts each turn with:

```python
if self._state.todos.items:
    self._state.todos.reset()
    yield TodoUpdate(items=())
self._state.plan_entries = 1 if self._state.is_plan else 0
if self._state.is_plan:
    self._state.update(permission_mode=PermissionMode.MANUAL)
```

It emits `TodoUpdate(items=...)` after a call changes the list, and
rewrites the all-denied finish to `"Plan rejected by user."` when
`state.is_plan`.

### Tools

```python
class EnterPlanModeTool(BaseTool):
    available_modes = frozenset({AgentMode.EXECUTE})

    async def execute(
        self, *, agent_state: AgentState | None = None,
    ) -> ToolResult:
        if agent_state is None:
            return _no_turn_state(self.name)
        agent_state.enter_plan()
        agent_state.plan_entries += 1
        return ToolResult(...research contract...)


class ProposePlanTool(BaseTool):
    available_modes = frozenset({AgentMode.PLAN})
    handles_permission_choice = True

    async def execute(
        self, title: object, plan_markdown: object, *,
        agent_state: AgentState | None = None,
        permission_mode: PermissionMode | None = None,
    ) -> ToolResult:
        if agent_state is None:
            return _no_turn_state(self.name)
        ...validate first...
        agent_state.update(
            mode=AgentMode.EXECUTE,
            permission_mode=permission_mode,
        )
        return ToolResult(...ack...)
```

`TodoWriteTool` uses `AgentMode.EXECUTE`; every other tool changes only
its `AgentState` annotation.

### `SessionManager`

```python
# constructor
self._permission_seed = PermissionMode.MANUAL
self._tool_manager = ToolManager(...)          # owns PermissionManager()

@property
def agent(self) -> AgentLoop:
    if self._agent_impl is None:
        self._agent_impl = AgentLoop(...)
        # Seed before subscribing: creation is not a live change.
        self._agent_impl.set_permission_mode(self._permission_seed)
        self._agent_impl.add_observer(self._on_agent_state_changed)
    return self._agent_impl

def _on_agent_state_changed(self, state: AgentState) -> None:
    self._permission_seed = state.permission_mode
    self._sm.notify_observers()

@property
def agent_mode(self) -> AgentMode: ...
@property
def permission_mode(self) -> PermissionMode: ...
@property
def todos(self) -> tuple[TodoItem, ...]: ...
def mode_label(self) -> str: ...
def enter_plan(self) -> None: ...
def set_mode(
    self, mode: AgentMode, *,
    permission_mode: PermissionMode | None = None,
) -> None: ...
def set_permission_mode(self, mode: PermissionMode) -> None: ...
```

Before the agent exists, `agent_mode` is EXECUTE, `permission_mode` is
the seed, and `todos` is empty.

## 1. `tools/base.py` — `AgentMode`

- Add `AgentMode(StrEnum)` and `ALL_MODES = frozenset(AgentMode)`; delete
  `MODE_EXECUTE` / `MODE_PLAN`.
- `available_modes: frozenset[AgentMode]`.
- Document the `permission_mode` keyword contract on `execute` next to
  `agent_state`: injected only for a tool that offers a
  permission-changing row (`handles_permission_choice = True`).
- Export `AgentMode` from `toddler/tools/__init__.py`.

## 2. `agent/state.py` — `AgentState`

- `git mv toddler/agent/loop_state.py toddler/agent/state.py`; rename
  the class and update every import (`agent/loop.py`,
  `tools/manager.py`, tool modules under `TYPE_CHECKING`, tests).
- Replace the dataclass with a class holding `_mode` /
  `_permission_mode` plus properties, so every assignment notifies.
- Implement `update()` as described; `_notify()` calls every observer.
- `enter_plan()` calls `update(mode=PLAN, permission_mode=MANUAL)`.
- Keep `is_plan`, `has_open_todos`, and `request_reminder`; compare
  `mode is AgentMode.PLAN`.
- `todos` and `plan_entries` stay plain attributes (no observers).

## 3. `tools/policy.py` — stateless permission policy

- Remove the constructor mode, `_mode`, the `mode` property, and
  `set_mode`.
- `decide(perm, scope, mode)` reads the passed mode; the docstring notes
  the mode comes from the agent state.
- Update the docstrings in `policy.py` that describe the session/loop
  ownership.

## 4. `ToolManager` — permission ownership and injection

- Construct `PermissionManager()` internally (no constructor mode).
- `decision_for(call, state)` calls
  `self._permission_manager.decide(perm, scope, state.permission_mode)`.
- `execute_gated` gains `permission_mode`; merge it into `extra_params`
  for a granted ASK alongside the ask-user payload.
- `await self.execute(...)` still injects `agent_state=state` for every
  call.

## 5. `AgentLoop` — long-lived state and turn preparation

- Constructor: build `self._state = AgentState()` (EXECUTE + MANUAL);
  expose the properties and observer delegation above.  There is no
  initial-mode parameter — gating is seeded through
  `set_permission_mode`, before a session attaches its observer.
- `run`: drop the `state` parameter and the default-state line; use
  `self._state` for availability, decisions, execution, and reminders.
- Turn start (before the first request): reset todos and emit the empty
  frame if the list was non-empty; reset `plan_entries`; pin MANUAL when
  starting in PLAN.
- `_execute_tool_calls`: use `self._state`; after each call's
  `ToolCallEnd`, `update = state.todos.take_update()` and yield a
  `TodoUpdate` when it changed. Remove the `state` parameter from
  `_execute_tool_calls` and `_execute_with_gating`.
- Plan rejection: the all-denied branch yields
  `AgentFinished(reason="Plan rejected by user.", stopped=True)` when
  `state.is_plan`.
- Approve-auto: compute
  `granted_permission = AUTO if chosen row is APPROVE_AUTO else None` and
  pass it to `execute_gated`; delete the post-execution
  `state.permission_mode = AUTO` write.
- Remove the loop's state write-back/plan-handler support; the loop no
  longer takes a state argument anywhere.

## 6. Tools — tool-applied internal state

- `plan.py`: `EnterPlanModeTool` calls `agent_state.enter_plan()` and
  then increments `plan_entries`; `ProposePlanTool` gains
  `permission_mode`, validates first, then
  `agent_state.update(mode=EXECUTE, permission_mode=permission_mode)`.
  Mark `handles_permission_choice = True` and update the docstrings.
- `todo.py`: `available_modes = frozenset({AgentMode.EXECUTE})`; the
  executor is unchanged.
- Every other tool: `AgentMode` declarations where present, `AgentState`
  in the `TYPE_CHECKING` annotation only. No runtime import of agent
  modules; the subprocess test stays.
- `ChoiceLevel.APPROVE_AUTO` docstring: the loop resolves the row to a
  `PermissionMode` and injects it; the tool applies it.

## 7. `SessionManager` — manual interventions and delegation

- Remove: `AgentLoopState`, `MODE_*`, `_perm_mgr`, `_todos_snapshot`,
  the old plan helpers (`_pin_manual_for_plan`, `_enter_plan_mode`,
  `_arm_execution`, `_finish_proposal`, `_leave_plan_mode`), the
  turn-state construction, the plan `ToolCallEnd` handlers, the turn-end
  mode write-back, and the `TodoUpdate` diff in `_run_phase`.
- Add: `_permission_seed`, the agent observer, `agent_mode`,
  `enter_plan`, `set_mode`, and delegated `todos` / `permission_mode`.
- `process_turn`: `if force_plan: self.enter_plan()` *before*
  `begin_turn()` — the first lifecycle broadcast then already reads
  PLAN, with no flash of the old label — then run the phase, forward
  events, and `mark_finished()` in the finally. No state handling.
- `_run_phase`: no `state` parameter and no TodoUpdate block.
- `set_permission_mode`: update the seed; if the agent exists, delegate
  (the state observer notifies), otherwise notify the state-machine
  observers directly.
- `new_conversation`, `resume_conversation`, `switch_session`: set
  `_agent_impl = None` so the next access builds a fresh state with the
  seed. Remove the snapshot/plan resets.
- Keep `cancel_turn`'s repair and persistence; the state survives the
  cancellation.

## 8. `SessionStateMachine` — lifecycle only

- Remove `next_pending_mode` (property, setter, import).
- `begin_turn()` takes no `force_plan`; the session calls
  `enter_plan()` before it when the turn is forced into PLAN.
- The docstring drops the plan-intent language.

## 9. CLI and web

- `cli/commands.py`: `/plan` and `/mode plan` call
  `session_mgr.enter_plan()`; `/mode manual|auto` calls
  `session_mgr.set_mode(AgentMode.EXECUTE, permission_mode=...)` so
  leaving an open plan and flipping gating is one update. Remove
  `_leave_plan`. `_format_mode_status` reads `session_mgr.agent_mode`.
- `web/ws.py` `_cmd_set_mode`: plan → `mgr.enter_plan()` under the busy
  guard; manual/auto → if `mgr.agent_mode is AgentMode.PLAN`, guarded
  `mgr.set_mode(EXECUTE, permission_mode=...)`, else
  `mgr.set_permission_mode(...)`. Drop the redundant explicit
  `session_info` broadcast; the state observer is the single path.
- `web/runners.py`: `gating_editable` and the post-turn refresh compare
  `mgr.agent_mode is AgentMode.PLAN`.
- `session_payload` is unchanged; it already reads `mode_label` and
  `permission_mode` from the session.

## 10. Tests

### New / rewritten

- `tests/test_agent_state.py` (renamed): mode/permission setters notify;
  `update()` with both fields notifies once; `enter_plan()` sets both and
  notifies once; no notification when nothing changed; defaults; todos;
  `plan_entries`; reminders.
- `tests/test_agent_loop.py`:
  - Configure the loop's state (`loop.state`, `loop.set_mode`,
    `loop.set_permission_mode`) instead of passing `state=` to `run`.
  - A run with a leftover todo list emits one empty `TodoUpdate` and
    starts bare; a `todo_write` during the run emits the update on the
    following request and the list is gone at the next run's start.
  - The plan-rejection finish is produced by the loop.
  - Approve-auto: the tool receives the injected `permission_mode`, the
    state ends AUTO, and a failed call leaves it unchanged.
  - Direct `_execute_with_gating` calls no longer take a state.
- `tests/test_tool_manager.py`: `PermissionManager().decide(perm, scope,
  mode)`; `decision_for` reads `state.permission_mode`;
  `execute_gated(permission_mode=AUTO)` injects it and `None` does not.
- `tests/test_tools_enter_plan_mode.py`: `enter_plan` sets PLAN + MANUAL
  and increments the entry count.
- `tests/test_tools_propose_plan.py`: granted `permission_mode` updates
  mode and permission together; `None` leaves permission alone; a
  malformed plan changes neither.
- `tests/test_registry.py`: keep the `agent_state` signature test; add a
  contract test that every tool offering `APPROVE_AUTO` declares
  `handles_permission_choice` and accepts `permission_mode`; keep the
  tools-do-not-import-agent subprocess test.

### Updated

- `tests/test_plan_mode.py`: seeds and assertions move from
  `state_machine.next_pending_mode` to `agent_mode` / the agent state
  (`session_mgr.agent.enter_plan()`, `session_mgr.agent.set_mode(...)`);
  the lifecycle assertions (RUNNING/FINISHED) stay; the auto approval
  still flips the session to AUTO.
- `tests/test_web_ws.py`: `agent_mode` instead of `next_pending_mode`;
  `permission_mode` reads the agent; drain `session_info` by type, since
  state notifications now fire inside tool execution (a frame may
  precede `tool_call_end`).
- `tests/test_tool_availability.py`: `AgentMode` sets and state helpers.
- `tests/test_agent_loop_state.py` is replaced by
  `tests/test_agent_state.py`.
- `tests/test_dummy_provider.py`, `test_renderer.py`,
  `test_compact_command.py`, `test_web_events.py`: should pass with the
  new wiring; adjust frame-order assumptions if any.

## 11. Docs

- Add this document.
- `docs/plans/agent-loop-state.md`: mark the per-turn state model
  superseded by this design; the state is long-lived, the loop owns it,
  and `next_pending_mode` is gone.
- `docs/plans/tool-manager.md`: the manager injects the live state and an
  optional granted `permission_mode`; the permission manager is
  stateless about the mode; the loop applies no post-call gating change.
- `docs/plans/tool-driven-plan-mode.md`: Revision 7 — AgentState,
  `AgentMode`, the resolved-permission injection, and tool-applied
  gating.
- `docs/plans/static-prefix-caching.md`: the session no longer constructs
  or snapshots turn state; the registry/prefix invariant is unchanged.

## 12. Edge cases

- **Plan stickiness**: a denied/cancelled/ended plan leaves
  `state.mode=PLAN`; the next `run()` starts in PLAN with
  `plan_entries=1`.
- **Approved plan**: the tool sets EXECUTE and, for the auto row, AUTO in
  one update; the next run starts in EXECUTE.
- **Malformed plan**: validation fails before the update; mode stays
  PLAN and gating is untouched.
- **Plan entry**: `enter_plan()` sets both fields; a second entry is
  already refused by availability.
- **Turn reset**: todos are cleared at each run start with one empty
  frame when the list was non-empty; `plan_entries` is recomputed.
- **Manual `/mode manual|auto` with an open plan**: one update sets
  EXECUTE and the new gating; one `session_info`.
- **Manual `/mode` during a running plan turn**: the web's frozen guard
  still refuses; the CLI only accepts commands at the prompt.
- **Conversation switch**: the agent is dropped; the new state starts
  EXECUTE with no todos; `_permission_seed` keeps the gating mode.
- **Cancelled turn**: the state persists (mode/plan intent included);
  the next run resets only the turn-scoped fields.
- **Standalone loop**: a session-less caller gets a fresh state per
  `AgentLoop`; manual interventions are the `enter_plan` /
  `set_mode` / `set_permission_mode` methods.
- **Direct tool calls**: control tools without `agent_state` still fail
  cleanly; the injected `permission_mode` is not in the schema or the
  stored call.
- **Injection safety**: only a granted `APPROVE_AUTO` row produces a
  permission value; ordinary approve/deny/feedback and question pauses
  never receive the keyword.
- **Observers**: synchronous, non-blocking; the session callback only
  updates the seed and notifies the state machine's UI observers.
- **Imports**: `tools` still imports no agent module at runtime;
  `AgentState` and `AgentMode` stay annotation/definition imports.

## 13. Verification

```bash
cd /Users/jiaxiao/PycharmProjects/playground/agents/coding

.venv/bin/ruff check toddler tests

.venv/bin/python -m pytest -q \
  tests/test_agent_state.py tests/test_agent_loop.py \
  tests/test_tool_manager.py tests/test_tool_availability.py \
  tests/test_plan_mode.py tests/test_tools_enter_plan_mode.py \
  tests/test_tools_propose_plan.py tests/test_tools_todo.py \
  tests/test_registry.py tests/test_call_prompt.py \
  tests/test_token_count_calibration.py tests/test_tools_question.py \
  tests/test_dummy_provider.py tests/test_web_events.py \
  tests/test_web_ws.py tests/test_web_server.py

.venv/bin/python -m pytest -q

cd website && npm run build
```

Expected: every suite green; the 15-tool list byte-identical across a
plan enter/approval cycle; the plan gate offers the auto row and the
session reports AUTO after it; a rejected plan resumes on the next
message; switching conversations clears the plan and todos but keeps the
gating mode.

## 14. Commit order

1. `refactor(tools): replace mode strings with an enum` — add
   `AgentMode`, update `available_modes`, availability, the state's
   `mode` type, and tests. No behavior change.
2. `refactor(agent): make the agent own its runtime state` — the
   structural commit: `AgentState` long-lived and constructed in the
   loop; permission mode into the state and the manager made stateless;
   observers; turn preparation, `TodoUpdate` emission, and the
   plan-rejection finish in the loop; `enter_plan()` atomically applied
   by the tool; the session, state machine, CLI, and web simplified;
   tests converted. Approve-auto is still applied by the loop here.
3. `refactor(tools): apply granted permissions in execute` — inject the
   resolved `permission_mode`, move the auto gating change into
   `propose_plan`, delete the loop's post-call write, and add the
   contract test.
4. `docs: record the agent-state design` — this document and the design
   record revisions.

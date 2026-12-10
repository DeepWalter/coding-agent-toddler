# ToolManager

> **Revision — module moved into tools.**  The manager and the
> availability policy now live together in `toddler/tools/manager.py`
> (the separate `toddler/agent/tool_availability.py` module is gone).
> The manager refers to `AgentState` only under `TYPE_CHECKING`, so
> `toddler.tools` still imports no agent module at runtime — the
> subprocess test pins it.  The tool names the availability rules key
> on moved to the registration-free `toddler/tools/names.py`, which the
> tool modules re-export; importing the manager therefore cannot
> reorder the serialized tool list.

> **Revision — agent-owned state.**  The manager now takes `AgentState`
> (was `AgentLoopState`) and reads the live gating mode from it; the
> permission policy is stateless (`decide(perm, scope, mode)`), so the
> manager constructs it without a mode.  `execute_gated` gained
> `permission_mode`: the loop resolves an `APPROVE_AUTO` row into the
> gating mode and the manager injects it into the granted call, which
> applies it inside `execute` — the loop no longer writes the mode after
> the call.  Every call receives `agent_state=state` (renamed from
> `loop_state`).  See `docs/plans/agent-state.md`.

> **Revision — gated execution moved in.** The per-call outcome now
> lives here too: `ToolManager.execute_gated(call, state=...,
> decision=..., verdict=..., answers=..., questions=..., declined=...)`
> maps an ALLOW/DENY decision and an ASK pause's settled answer to the
> `ToolResult` and a public `CallEffect` (`CONTINUE` / `DENIED` /
> `CANCELLED`).  The loop keeps the pause channel, the
> `ToolCallStart`/`AgentPaused`/`ToolCallEnd` stream, the approve-auto
> mode flip (it alone sees the chosen row), and the batch-level stop
> decisions; only the result/effect mapping moved.

> **Revision — lifecycle refactor landed.** The state machine now tracks
> only the session lifecycle (`SessionStateMachine` / `SessionMode`:
> IDLE, RUNNING, FINISHED); PLAN/EXECUTE is the turn's own
> `AgentLoopState.mode`.  The cross-turn plan intent is
> `SessionStateMachine.next_pending_mode`, seeded into the turn at start
> and written back from the finished turn's mode.  The session's
> `ToolCallEnd` handlers remain as one-line mirrors of the turn state
> into that intent — they no longer transition the machine — so section
> 3's "machine sync" bullets and the transitional edge case below read
> as the earlier design where they disagree.

## Context

`AgentLoop` currently takes five tool collaborators and reaches into each:

- `tool_registry` — serialized schemas per request, tool lookup.
- `tool_executor` — running the call and taking its checkpoint.
- `permission_manager` — the gate's decision.
- `availability` (`ToolAvailabilityPolicy`) — the mode/todo rules.
- the `AgentLoopState` parameter — the live mode and todos the rules read.

The loop also owns the pieces that glue them together: `_decision_for`
(classify the call, consult the gate), `_Verdict`, the ask-prompt build,
and the unknown-tool / blocked paths. `SessionManager` builds all four
collaborators and threads a state-reading closure into the executor as
defense in depth.

At the same time, the three tools that act on the *turn* rather than the
world — `enter_plan_mode`, `propose_plan`, `todo_write` — cannot reach
the live loop state. The session infers their effects from
`ToolCallEnd` events and writes the state on their behalf.

A single `ToolManager` should own the tool stack and expose the
operations the loop needs: schemas, availability, decisions, call
prompts, and execution. Every tool should receive the turn's state at
execution time; the three control tools write it, the rest read it or
ignore it.

Non-goals: a new tool base class, changes to the catalog or the
availability rules, changes to the pause/answer protocol, persistence.

## Decisions

- **Location: `toddler/agent/tool_manager.py`.**  The manager's
  availability API takes `AgentLoopState`, which is agent state.  Putting
  it in `tools/` would create a `tools -> agent` runtime import edge and
  invert the package layering (agent composes tools, not the other way
  round).  `tools/` stays free of runtime agent imports; its
  `AgentLoopState` annotations are `TYPE_CHECKING`-only.
- **A coordinator, not a replacement.**  `ToolRegistry`,
  `ToolAvailabilityPolicy`, `PermissionManager`, and `ToolExecutor` keep
  their jobs; the manager composes the registry, policy, and executor
  (the permission manager travels in the turn state) and is the loop's
  single entry point.  `ToolAvailabilityPolicy` stays a separate,
  unit-tested rule table rather than being inlined.
- **`ToolDecision` replaces `_Verdict`.**  The gate's answer and the
  permission tier that ordered the checkpoint travel together, so the
  pause and the execution cannot disagree about what was asked.  It moves
  from `agent/loop.py` to `agent/tool_manager.py` and becomes public.
- **Availability is enforced in the manager, not the executor.**  The
  loop keeps its pre-gate check (so an unavailable call never opens an
  approval card), and `ToolManager.execute` checks again before the
  checkpoint as defense in depth.  `ToolExecutor.unavailable_reason` is
  removed: it existed only because the loop and executor could not share
  the turn state; the manager can.
- **State is a per-call parameter, never stored.**  The manager is
  session-scoped and the state is turn-scoped; a stored state would go
  stale between turns and inside a batch.  Every availability/execution
  call takes the `AgentLoopState` the loop is currently running.
- **The loop receives the turn state; it does not own it.**  The session
  constructs one local state per turn — it is the only component that
  knows the cross-turn mode and plan-entry seed, and it owns the shared
  todo object and the live permission manager — and passes it to
  `run(state=...)`.  An internal loop field plus `reset_state()` would
  make a long-lived object carry turn state, risk reusing a stale turn
  when a reset is missed, and give the session a second way to reach the
  same object.  The parameter matches the state's lifetime: one run.
  Once the ToolManager refactor lands, the session keeps no
  `_loop_state` field at all; the local lives through `process_turn`
  and is read after the run for cross-turn reconciliation.
- **Every tool's `execute` takes the turn state.**  A tool acts on
  external state (files, shell) or internal state (the turn) or both; one
  uniform `loop_state` keyword makes that a single contract.  It is
  keyword-only and optional (`None` for direct callers and tests); the
  manager always passes the real object.  Only the control tools
  (`enter_plan_mode`, `propose_plan`, `todo_write`) read or write it
  today, and only they have to handle `None`.  The annotation is
  `TYPE_CHECKING`-only, so importing a tool module never imports
  `agent.loop_state` (which would otherwise be a cycle); a subprocess
  test pins that `toddler.tools` never imports `toddler.agent` at
  runtime.
- **The turn state carries the live permission manager.**  The session
  keeps owning the `PermissionManager`; `AgentLoopState` holds a
  reference and exposes `permission_mode` as a write-through property.
  There is one mode, not a copy — `/mode`, the gate, the UI, and a tool
  that changes gating all read the same object.
- **The live todo list is turn-scoped; the session keeps a display
  snapshot.**  `AgentLoopState.todos` is a fresh `TodoState` per turn
  (the dataclass default), written by `todo_write`.  `SessionManager`
  keeps only `_todos_snapshot: tuple[TodoItem, ...]` for `hello.todos`,
  `todo_reset_warning`, and the turn-start empty frame.  The snapshot is
  updated when a `TodoUpdate` is emitted and in the turn's `finally`, so
  a cancelled turn's last mutation is still displayable.  The session no
  longer holds a live `TodoState` object.
- **Control tools apply their own turn effects.**  `enter_plan_mode`
  sets `mode=PLAN` and increments `plan_entries`; `propose_plan` sets
  `mode=EXECUTE` after a successful validation; `todo_write` replaces
  `state.todos`.  The session's `ToolCallEnd` handlers shrink to syncing
  the cross-turn machine (they disappear with the lifecycle refactor
  described in the previous design discussion).
- **"Approve with auto" is a gate-wide choice, not a plan-tool
  behavior.**  The loop is the only layer that sees which approve row
  was chosen.  `ChoiceLevel.APPROVE_AUTO` marks the row;
  `propose_plan` merely offers it, and the loop sets
  `state.permission_mode = AUTO` after the gated call succeeds.  The
  plan tool never imports `PermissionMode`.

## API

```python
@dataclass(frozen=True)
class ToolDecision:
    """The gate's answer for one call: what it does, and what was decided."""

    permission: Permission | None   # None: the classification raised
    decision: Decision

    @property
    def mutating(self) -> bool:
        """Whether the executor should checkpoint before running.

        A tier that could not be read counts as mutating: the call is
        about to run on an approval, and the safe direction is a
        checkpoint it may not have needed.
        """
        return self.permission is None or self.permission.is_mutating


class ToolManager:
    """The tool boundary one agent run talks to.

    Owns the registry, availability policy, and executor.  The loop asks
    for schemas, a decision, a prompt, and the result; it never reaches
    into the pieces.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        checkpoint_cb: CheckpointCallback | None = None,
    ) -> None: ...

    # -- registry -------------------------------------------------------

    def to_api_schemas(self) -> list[dict]:
        """The serialized tool list for a request (byte-stable)."""

    def get(self, tool_name: str) -> BaseTool | None:
        """Resolve a tool, or ``None`` for an unknown name."""

    def register(self, tool: BaseTool) -> None:
        """Register a tool (tests and plugins); reaches the next request."""

    # -- availability ---------------------------------------------------

    def unavailable_reason(
        self, tool_name: str, state: AgentLoopState,
    ) -> str | None:
        """Why *tool_name* may not run in *state*, else ``None``."""

    # -- permission -----------------------------------------------------

    def decision_for(
        self, call: ToolCall, state: AgentLoopState,
    ) -> ToolDecision:
        """Classify *call* and consult the gate's mode from *state*.

        Unknown tool -> ``Decision.ALLOW`` (the executor owns the
        "Unknown tool" path).  A classification failure logs and asks;
        ``permission=None`` makes it checkpoint as mutating.
        """

    # -- prompt ---------------------------------------------------------

    def build_call_prompt(self, call: ToolCall) -> ToolCallPrompt:
        """Build the approve/deny card for *call*.

        Raises for invalid arguments; the loop turns that into the
        correctable "Invalid <tool> call" result.  An unknown tool is
        unreachable here — it never reaches ``Decision.ASK``.
        """

    # -- execution ------------------------------------------------------

    async def execute(
        self,
        call: ToolCall,
        *,
        state: AgentLoopState,
        decision: ToolDecision,
        extra_params: dict[str, Any] | None = None,
    ) -> ToolResult:
        """Enforce availability, then run *call* under *decision*.

        An unavailable call returns the policy's failed result without a
        checkpoint or a run.  Otherwise the executor takes the checkpoint
        ordered by ``decision.mutating`` and runs the tool, injecting
        *extra_params* for a paused ask-user call.  An unknown tool is
        answered by the executor's "Unknown tool" result.

        Every call also receives ``loop_state=state`` — the same mutable
        object the loop holds, so a mode or todo change is visible to
        the next call.  Tools that do not act on the turn ignore the
        keyword.
        """
```

`AgentLoopState` gains the shared manager and a write-through
property:

```python
@dataclass
class AgentLoopState:
    mode: str
    todos: TodoState = field(default_factory=TodoState)
    plan_entries: int = 0
    permission_manager: PermissionManager = field(
        default_factory=PermissionManager, repr=False,
    )

    @property
    def permission_mode(self) -> PermissionMode:
        """The live gating mode — the session's manager, not a copy."""
        return self.permission_manager.mode

    @permission_mode.setter
    def permission_mode(self, mode: PermissionMode) -> None:
        self.permission_manager.set_mode(mode)
```

Every concrete `execute` gains the same keyword-only parameter:

```python
async def execute(
    self, <model parameters>,
    *, loop_state: AgentLoopState | None = None,
) -> ToolResult: ...
```

- The default keeps direct calls and existing tests valid; the manager
  always supplies the object.
- Tools that do not act on the turn ignore it.  The three control tools
  return a failed result when it is `None` (a direct call with no turn),
  rather than silently doing nothing.
- `AgentLoopState` is imported under `TYPE_CHECKING` in each tool module
  for the annotation; runtime code only touches attributes on the object
  the manager passed.

Implementation notes:

- `decision_for` is the body of today's `AgentLoop._decision_for`, plus
  the tool lookup: `get_permission` / `get_file_scope` inside one
  `try`, `state.permission_manager.decide(perm, scope)`, and the unknown
  case answered with `ToolDecision(None, Decision.ALLOW)`.
- `execute` reuses `ToolAvailabilityPolicy.unavailable_reason` and
  builds the same `ToolResult(tool_id=..., tool_name=..., success=False,
  output="", error=reason)` the loop builds today.
- `register` is the only mutator of the registry; the session and tests
  use it, the loop does not.
- `to_api_schemas` delegates verbatim so the prefix-cache invariant is
  untouched.

## 1. New `toddler/agent/tool_manager.py`

Contents:

- `ToolDecision` (moved from `_Verdict`).
- `ToolManager`, as above.

Imports: `toddler.agent.loop_state.AgentLoopState`,
`toddler.agent.tool_availability.ToolAvailabilityPolicy`,
`toddler.tools.base` (types), `toddler.tools.executor` (callback,
executor), `toddler.tools.policy` (decision, permission),
`toddler.tools.prompts.ToolCallPrompt`,
`toddler.tools.registry.ToolRegistry`.

No import of `AgentLoop`; `agent -> tools` stays the only direction.
`toddler/agent/__init__.py` does not re-export it (same as
`ToolAvailabilityPolicy` and `AgentLoopState`); callers import the
module.

## 2. `AgentLoop`

### Constructor

```python
def __init__(
    self,
    llm_provider: BaseLLMProvider,
    tool_manager: ToolManager,
    settings: Settings,
    *,
    context: ContextManager,
) -> None:
```

Remove `tool_registry`, `tool_executor`, `permission_manager`, and
`availability` parameters and the `_registry` / `_executor` /
`_perm_mgr` / `_availability` fields.  Keep `_pending` (the pause
channel) — the pause stays loop-owned because it yields `AgentPaused`.

Update the class docstring: the loop owns the turn and the pause;
`ToolManager` decides and executes.

### Request path

```python
tools = self._tools.to_api_schemas()
```

### Tool-call path

- Pre-gate refusal:
  ```python
  reason = self._tools.unavailable_reason(call.tool_name, state)
  ```
- Decision:
  ```python
  decision = self._tools.decision_for(call, state)
  ```
  (drop the separate `tool = self._registry.get(...)` lookup — the
  manager builds the prompt).
- Prompt:
  ```python
  prompt = self._tools.build_call_prompt(call)
  ```
  The existing `try/except` stays; a raise becomes the failed
  "Invalid <tool> call" result.
- Execution:
  ```python
  result = await self._tools.execute(
      call, state=state, decision=decision, extra_params=extra_params,
  )
  ```
- `_execute_with_gating` gains `state: AgentLoopState` and passes it
  through.
- `_execute_with_gating` keeps its unknown-tool guard and DENY branch,
  resolving with `self._tools.get(...)` for `blocked_message`.

### Approve with auto

`_PendingApproval` gains:

```python
@property
def chosen_row(self) -> PromptChoice | None:
    """The row the answer selected, for a single-choice pause."""
    if self.choices.type is not ChoiceType.SINGLE or not self.answers:
        return None
    rows = self.choices.data
    index = self.answers[0].choice
    if 0 <= index < len(rows):
        return rows[index]
    return None
```

In `_execute_with_gating`'s granted branch, after the call succeeds:

```python
result = await self._tools.execute(...)
if (
    result.success
    and pending.chosen_row is not None
    and pending.chosen_row.level is ChoiceLevel.APPROVE_AUTO
):
    state.permission_mode = PermissionMode.AUTO
return result, _CallEffect.CONTINUE
```

The call runs under the old mode; the switch applies to the calls after
it.  A failed call (a malformed plan) does not change gating.

### Cleanup

- Delete `_decision_for` and `_Verdict`.
- Drop imports: `ToolAvailabilityPolicy`, `ToolExecutor`, `ToolRegistry`
  (TYPE_CHECKING), `Permission`, `PermissionManager`.  Keep `Decision`,
  `ToolCall`, `ToolResult`, `blocked_message`, `ChoiceLevel`,
  `PermissionMode`, prompts types.
- `run()` still defaults a missing state to
  `AgentLoopState(mode=MODE_EXECUTE)`.

## 3. `SessionManager`

In `__init__`, replace the registry/availability/executor constructions:

```python
self._tool_manager = ToolManager(
    create_default_registry(scope_policy=self._scope_policy),
    checkpoint_cb=create_checkpoint_callback(
        ckpt_manager=self._ckpt_mgr,
    ),
)
```

- Keep `self._perm_mgr = PermissionManager()`: the session owns the
  gating mode.  It is not handed to the manager; it is seeded into the
  turn's state, which is a local — not a `self._loop_state` field:
  ```python
  turn_state = AgentLoopState(
      mode=self._sm.get_mode_hint(),
      plan_entries=int(self._sm.is_plan),
      permission_manager=self._perm_mgr,
  )   # todos defaults to a fresh TodoState for this turn
  ```
  `process_turn` passes it to `_run_phase(..., state=turn_state)`, which
  passes it to `agent.run(state=turn_state)`.  The local lives for the
  turn and dies with the generator; nothing outside the run reads it
  once the executor closure is gone.  After the run it is available for
  cross-turn reconciliation (the lifecycle refactor's plan flag).
- Replace `self._todo_state` with `self._todos_snapshot: tuple[TodoItem,
  ...] = ()` — the display-only value described below.
- Remove `self._registry`, `self._availability`, `self._executor`,
  `_unavailable_reason`, and `self._todo_state`.
- `permission_mode` and `set_permission_mode` are unchanged: they read
  and write `self._perm_mgr`, which the live state references.
- `agent` property:
  ```python
  AgentLoop(
      llm_provider=self._llm,
      tool_manager=self._tool_manager,
      settings=self._settings,
      context=self._ctx,
  )
  ```
- Imports drop `ToolExecutor`, `ToolAvailabilityPolicy`, `MODE_EXECUTE`,
  `MODE_PLAN` (the tools set their own modes), and `TodoState` (only
  `TodoItem` and `has_unfinished_todos` remain for the snapshot and the
  warning), keep `PermissionManager`; add `ToolManager`.
- The `ToolCallEnd` handlers become cross-turn sync only:
  - `_enter_plan_mode`: on success and an EXECUTING machine, transition
    the machine to PLAN and pin MANUAL; it no longer writes the turn
    state's mode / `plan_entries` (the tool did).
  - `_arm_execution`: transition the machine to EXECUTING; it no longer
    writes the turn state's mode.
  - These disappear when PLAN/EXECUTE leave the state machine
    (the lifecycle refactor), leaving the session's turn-end
    reconciliation to set the cross-turn plan flag from the final
    `turn_state.mode`.

## 4. `ToolExecutor`

- Remove `unavailable_reason` from the constructor, the field, and the
  pre-check block.
- Docstring: it runs what the gate cleared and takes the checkpoint the
  caller's decision orders; availability and permission are the
  `ToolManager`'s job.  It stays a public, independently testable class
  (`tests/test_call_description.py` drives it directly).
- `ToolAvailabilityPolicy`'s module docstring: the second check is now
  `ToolManager.execute`, not the executor.

## 5. Turn state at execution time

Every concrete `execute` adds `*, loop_state: AgentLoopState | None =
None` — `files.py` (3), `git.py` (5), `plan.py` (2), `question.py` (1),
`search.py` (2), `shell.py` (1), `todo.py` (1).  The tools that ignore
it are untouched otherwise; the three below use it.  They return a
failed result when it is `None`, so a direct call without a turn fails
cleanly instead of doing nothing.  The abstract `BaseTool.execute`
docstring documents the convention: the state is the turn context, and
only control tools may write it.

### `TodoWriteTool`

- Drop the constructor and `self._todo_state`; the class no longer holds
  a target.
- The state becomes an execution argument:
  ```python
  async def execute(
      self, todos: object, *,
      loop_state: AgentLoopState | None = None,
  ) -> ToolResult:
      if loop_state is None:
          return _no_turn_state(self.name)
      ...
      loop_state.todos.replace(items)
  ```
- Validation, the ack text, and the result shape are unchanged.  The
  tool is now a pure `(parameters, state) -> result` function.

### `EnterPlanModeTool`

```python
async def execute(
    self, *, loop_state: AgentLoopState | None = None,
) -> ToolResult:
    if loop_state is None:
        return _no_turn_state(self.name)
    loop_state.mode = MODE_PLAN
    loop_state.plan_entries += 1
    return ToolResult(...)
```

The availability pre-check has already established EXECUTE mode, a
spent-or-unspent cycle, and no open todos.  The session's handler keeps
the machine in sync (section 3).

### `ProposePlanTool`

```python
async def execute(
    self, title: object, plan_markdown: object, *,
    loop_state: AgentLoopState | None = None,
) -> ToolResult:
    if loop_state is None:
        return _no_turn_state(self.name)
    ...validate...
    loop_state.mode = MODE_EXECUTE
    return ToolResult(...)
```

The mode flips only after validation succeeds, so a malformed plan
leaves the turn in PLAN.  Denied or feedback-redirected proposals never
run `execute`, so they leave the mode alone.

`_no_turn_state(name)` is a small shared helper (in `tools/base.py`)
returning the failed `ToolResult` with a message that the tool must run
through the agent loop.  The three tools can also define it locally; one
helper keeps the text identical.

### `create_default_registry`

- Remove the `todo_state` parameter and the `isinstance(...,
  TodoWriteTool)` branch; every catalog tool is constructed the same
  way:
  ```python
  registry.register(type(definition)(scope_policy=scope_policy))
  ```
- Update the factory docstring; the "shared todo list" paragraph goes
  away.

### `SessionManager` and todos

- Calls `create_default_registry(scope_policy=self._scope_policy)`.
- `self._todos_snapshot: tuple[TodoItem, ...] = ()` replaces
  `self._todo_state`.  It is the display-only value: `hello.todos`
  serializes it, `todo_reset_warning` checks it, and a turn start clears
  it (emitting one empty `TodoUpdate` when it was non-empty).
- The live list is `turn_state.todos`, a fresh `TodoState` per turn.
  `todo_write` mutates it through the injected state; availability and
  the request reminder read it from the same object.
- `_run_phase` takes the turn state and updates the snapshot when it
  emits an update:
  ```python
  if isinstance(event, ToolCallEnd):
      update = state.todos.take_update()
      if update is not None:
          self._todos_snapshot = update
          yield TodoUpdate(items=update)
  ```
  The `finally` in `process_turn` also sets
  `self._todos_snapshot = turn_state.todos.items`, so a turn closed
  after a `todo_write` ran but before the event loop emitted its update
  still shows the last list; a cancelled turn's snapshot is exactly what
  the last emitted (or final) state was.
- `new_conversation`, `resume_conversation`, and `switch_session` clear
  the snapshot with `self._todos_snapshot = ()` instead of
  `self._todo_state.reset()`.

### `ToolManager.execute`

```python
injected = dict(extra_params or {})
injected["loop_state"] = state
return await self._executor.execute(
    call,
    mutating=decision.mutating,
    extra_params=injected,
)
```

Every tool receives the keyword.  The `extra_params` docstring broadens
from "arguments for a paused ask-user call" to "caller-injected private
arguments (ask answers, turn state)" — they are never part of the
model's schema or the stored call.

### Tool annotations

Every tool module annotates `AgentLoopState` under `TYPE_CHECKING` for
the parameter; at runtime the tools only touch attributes on the object
the manager passed.  `MODE_PLAN`/`MODE_EXECUTE` come from `tools.base`,
so the tools need no agent import.  A subprocess test pins the runtime
rule: `import toddler.tools` must not import `toddler.agent`.

### Approve with auto

- `toddler/tools/prompts.py`:
  - `ChoiceLevel.APPROVE_AUTO = "approve_auto"`.
  - `PromptChoices.verdict`: `APPROVE` and `APPROVE_AUTO` both answer
    `GRANTED`; the level, not the title, remains the discriminator.
- `ProposePlanTool._prompt_choices` returns:
  ```python
  PromptChoices(
      type=ChoiceType.SINGLE,
      data=(
          PromptChoice("Approve", ChoiceLevel.APPROVE),
          PromptChoice(
              "Approve and run automatic", ChoiceLevel.APPROVE_AUTO,
          ),
          PromptChoice("Deny", ChoiceLevel.DENY),
          PromptChoice(
              "Tell Toddler what to do instead", ChoiceLevel.FEEDBACK,
          ),
      ),
  )
  ```
- `AgentLoop._execute_with_gating` applies `state.permission_mode =
  AUTO` after the approved call succeeds (section 2).  The shared
  manager makes `/mode`, the next decision, and the UI see it at once;
  the plan's machine transition broadcasts the new `session_info`.
- The mode persists between turns — it is the session's manager, the
  same as `/mode auto` (matching the old "approve with auto accept"
  design).
- Web: `types.ts`'s `ChoiceLevel` union gains `'approve_auto'`, and
  `ConsoleDockPausePrompt.vue` styles it as a primary action alongside
  `'approve'`.  The row index is what travels back; the server decides
  the meaning.
- A future INTERACT tool that offers the same row gets the same mode
  change with no extra code.  For the UI, the plan approval's machine
  transition broadcasts the new `session_info`; a non-plan tool offering
  the row would need an explicit observer notification (the session can
  compare the mode around each `ToolCallEnd`).

### Trade-offs

- **Every catalog tool's signature changes.**  It is mechanical, but the
  diff touches all seven tool modules.  The optional default keeps direct
  call sites and the `**kwargs`-based test tools valid; only the three
  control tools handle `None`.
- **Interface segregation.**  Twelve tools accept a parameter they
  ignore; a reader cannot tell from the signature whether a tool acts on
  the turn.  The convention is documented on `BaseTool`.
- **Write scope.**  Every tool can now mutate the turn state.  Tools are
  trusted code; only the control tools do so today, and code review is
  the boundary.  A read-only view can be added later if the catalog
  grows.
- **Prompt time is not covered.**  `build_call_prompt` does not receive
  the state; a tool that wants state-dependent rows would need the same
  parameter there as a follow-up.
- A direct `ToolExecutor` caller running a control tool must pass
  `loop_state` via `extra_params`; the manager is the supported path.

### Tests

- `tests/test_registry.py`: delete
  `test_the_factory_shares_the_passed_todo_state`; the factory no longer
  takes the argument.  The order/instance tests stay.
- `tests/test_tools_todo.py`: construct `TodoWriteTool()` everywhere and
  pass `loop_state` to each `execute`; add one test that the tool holds
  no state between calls (two executes with different states write to
  different lists), and one that a `None` state fails cleanly.
- `tests/test_tools_enter_plan_mode.py`,
  `tests/test_tools_propose_plan.py`: pass a state to `execute`; assert
  that a successful entry sets PLAN and increments `plan_entries`, and a
  successful proposal sets EXECUTE (a malformed one leaves it PLAN); a
  `None` state fails cleanly.
- A new signature test (in `tests/test_tool_manager.py` or
  `tests/test_registry.py`): every catalog tool's `execute` accepts the
  `loop_state` keyword, so a future tool cannot forget the contract.
- A new subprocess test: `import toddler.tools` does not import
  `toddler.agent` (the annotation stays `TYPE_CHECKING`-only), mirroring
  the context/tools import test.
- `tests/test_call_prompt.py`: the new level answers GRANTED.
- `tests/test_plan_mode.py`: the plan flow now reaches the same
  assertions through tool-applied state; a malformed plan leaves PLAN;
  an "approve and run automatic" answer flips the session to AUTO and
  the next write does not pause.  Tests that seed
  `session_mgr._todo_state.replace(...)` seed
  `session_mgr._todos_snapshot = (...)` instead; add a case where a
  cancelled turn after a `todo_write` leaves the snapshot populated and
  the next turn clears it.
- `tests/test_tools_todo.py`'s `TodoState` unit tests stay (the class
  is unchanged); the tool tests move to the execution-state contract.
- `tests/test_web_ws.py` / `tests/test_web_events.py`: the prompt
  payload carries the `approve_auto` level; answering it shows AUTO in
  the next `session_info`.

## 6. Tests

### New `tests/test_tool_manager.py`

- Registry surface: `to_api_schemas` equals the registry's; `get`
  resolves and returns `None`; `register` reaches the next schema list.
- Availability: delegates to the policy (one allowed case, one refused
  case, unknown -> `None`).
- `decision_for(call, state)`:
  - unknown -> `(None, ALLOW)`;
  - READ under MANUAL -> ALLOW; WRITE under MANUAL -> ASK; WRITE under
    an AUTO state -> ALLOW; a restricted scope -> DENY;
  - classification raises -> ASK with `permission is None` and
    `mutating` true.
- `build_call_prompt`: a tool's prompt comes back; invalid arguments
  raise.
- `execute`:
  - available call runs, `extra_params` are injected, the result carries
    the call id;
  - unavailable call returns the policy error, does not run, and does
    not checkpoint;
  - `decision.mutating` orders the checkpoint (mutating decision -> one
    checkpoint; non-mutating -> none);
  - unknown tool returns the executor's "Unknown tool" result;
  - every call receives `loop_state` (the same object the loop holds, so
    a mutation is visible); the test tools accept it through `**kwargs`.
- The permission mode comes from the state's manager: flipping
  `state.permission_mode` changes the next decision.

### `tests/test_tool_availability.py`

- Keep the declaration, prompt-drift, policy-matrix, and end-to-end
  cache-invariant tests.
- Replace the two `ToolExecutor` refusal/run tests with
  `ToolManager.execute` equivalents (the unavailable call must not run
  or checkpoint; the available call runs).

### `tests/test_agent_loop.py`

- Replace the `executor` fixture with a `manager(registry)` fixture
  (`ToolManager(registry)`), and `loop` with
  `AgentLoop(MockLLMProvider(), manager, settings, context=conv_ctx)`.
- Convert every direct construction (about 30) the same way.
- Where a test passes a custom checkpoint callback, use
  `ToolManager(registry, checkpoint_cb=cb)`.
- Where a test passed `PermissionManager(mode)`, build
  `AgentLoopState(..., permission_manager=PermissionManager(mode))` and
  pass it to `run(state=...)`; drop the constructor argument.
- The `_loop(...)` helpers that build a loop per test change their
  executor argument to a manager.
- `_Verdict(Permission.WRITE, Decision.ASK/DENY)` ->
  `ToolDecision(...)` imported from `agent.tool_manager`.
- The two direct `_execute_with_gating(...)` calls gain an
  `AgentLoopState(mode=MODE_EXECUTE)`.
- `TestDynamicToolSchemas` registers through `manager.register(...)`.
- Add an approve-and-run-automatic test: a gate whose granted row is
  `APPROVE_AUTO` flips the state's mode after a successful call and not
  after a failed one.

### `tests/test_token_count_calibration.py`

Two direct `AgentLoop(...)` constructions become
`AgentLoop(provider, ToolManager(registry), settings, context=ctx)`.

### Unchanged

- `tests/test_dummy_provider.py`, `tests/test_compact_command.py`,
  `tests/test_renderer.py` drive `SessionManager` and should pass with
  the new wiring.
- `tests/test_call_description.py` and `tests/test_tools_question.py`
  exercise `ToolExecutor` / prompts directly and are unaffected beyond
  the new choice level.

## 7. Docs

- Add this document.
- `docs/plans/agent-loop-state.md`: the executor keeps no availability
  hook any more; note that `ToolManager` (this plan) supersedes the
  `unavailable_reason` closure described in section 3; the turn state
  now carries the permission manager and the control tools write it;
  the live todo list is turn-scoped and the session keeps only a
  display snapshot.
- `docs/plans/static-prefix-caching.md`: the defense-in-depth check is
  `ToolManager.execute`; the session builds one `ToolManager`; the loop
  takes schemas and decisions from it; the plan tool no longer needs the
  session to infer its mode change; the live todo list is turn-scoped
  and the session keeps only the display snapshot.
- `docs/plans/tool-driven-plan-mode.md`: Revision 5 — the approval gate
  offers "Approve and run automatic" through `APPROVE_AUTO`, applied by
  the loop; the plan tool applies its own mode transition.
- Keep the invariant explicit: one registry object, one serialized tool
  list per conversation; availability is per-call and never a registry
  change.

## 8. Edge cases

- **Unknown tool:** `decision_for` -> ALLOW; `execute` -> the executor's
  "Unknown tool" result.  It never asks.
- **Unavailable call:** refused before the gate (no card) and again in
  `execute` (no checkpoint, no run).
- **Same-batch transition:** availability and decisions read the live
  state; an `enter_plan_mode` or approved `propose_plan` earlier in the
  batch changes the calls behind it.
- **Classification failure:** ASK, `permission=None`, checkpoint as
  mutating.
- **Invalid ask arguments:** `build_call_prompt` raises; the loop turns
  it into the correctable failed result and continues.
- **Blocked (DENY):** `blocked_message` needs the resolved tool; unknown
  tools never reach DENY.
- **Mid-turn registration:** `manager.register` reaches the next
  request; schemas are rebuilt each iteration (existing test).
- **Permission mode change mid-turn:** the shared manager makes `/mode`
  and a tool-driven `state.permission_mode` visible to the next
  decision; the state property is a write-through, not a copy.
- **Direct manager use:** `execute` requires a state; a caller with no
  session passes a fresh `AgentLoopState(mode=MODE_EXECUTE)` (as
  `AgentLoop.run` does).
- **Direct executor use:** ordinary tools work without a state (the
  parameter defaults to `None`); a control tool returns its clean
  "requires the turn state" failure unless the caller injects
  `loop_state` via `extra_params`.
- **Mutate last:** a control tool applies its state change only after
  its own validation succeeds, so a failed call leaves the turn as it
  was.
- **Write scope:** every tool *can* mutate the state, but only the
  control tools do; the convention is documented on `BaseTool`.
- **Todo ownership:** the live list is `turn_state.todos`, fresh each
  turn; the session's `_todos_snapshot` is display-only.  A turn start
  clears it and emits the empty frame only when it was non-empty.
- **Cancel after a todo_write:** `process_turn`'s `finally` copies
  `turn_state.todos.items` into the snapshot, so a turn closed before
  the update frame was emitted still shows the last list; the next turn
  clears it.
- **Reconnect mid-turn:** `hello.todos` reads the snapshot, which is
  updated as each `TodoUpdate` is emitted.  A tab joining between the
  tool's mutation and the frame sees the last emitted list — the same
  granularity the live panels have.
- **Checkpoint ordering:** `decision.mutating` is the only input; the
  executor no longer inspects availability.
- **Approve with auto:** the mode flips after the approved call
  succeeds; a malformed plan leaves both the mode and gating alone.  The
  session's next observer broadcast carries AUTO.
- **Machine sync (transitional):** the session's `ToolCallEnd` handlers
  still transition `AgentStateMachine`; the tools write only the turn
  state.  When PLAN/EXECUTE leave the machine, the handlers are deleted
  and the session derives the cross-turn plan flag from the final state.
  (Landed: the machine is `SessionStateMachine` with IDLE/RUNNING/
  FINISHED; the handlers mirror the turn mode into `next_pending_mode`,
  and the turn-end `finally` records the final mode as the next turn's
  intent.)
- **No import cycle:** `agent/tool_manager.py` imports agent state and
  tools; `tools/` imports no agent module at runtime (annotations only,
  under `TYPE_CHECKING`).  A subprocess test pins it.

## 9. Verification

```bash
cd /Users/jiaxiao/PycharmProjects/playground/agents/coding

.venv/bin/ruff check toddler tests

.venv/bin/python -m pytest -q \
  tests/test_tool_manager.py tests/test_tool_availability.py \
  tests/test_agent_loop.py tests/test_token_count_calibration.py \
  tests/test_plan_mode.py tests/test_tools_todo.py \
  tests/test_tools_enter_plan_mode.py tests/test_tools_propose_plan.py \
  tests/test_registry.py tests/test_call_description.py \
  tests/test_call_prompt.py tests/test_tools_question.py \
  tests/test_dummy_provider.py tests/test_web_events.py \
  tests/test_web_ws.py

.venv/bin/python -m pytest -q

cd website && npm run build
```

Expected: every suite green; the 15-tool list byte-identical across a
plan enter/approval cycle (the existing cache-invariant test); the plan
gate offers the auto row and the session reports AUTO after it; the CLI
and web show no behavior change apart from the new row.  The interactive
plan flow still needs a TTY at the approval gate (unchanged).

## 10. Commit order

1. `refactor(agent): add ToolManager and ToolDecision` — the new module,
   the `AgentLoopState.permission_manager` property, and
   `tests/test_tool_manager.py`; production is not wired yet.
2. `refactor(agent): route the loop through ToolManager` — the loop and
   session wiring, the manager-based test conversions, and the
   availability test move.  The executor's hook is now unused but still
   present.
3. `refactor(tools): drop the executor's availability hook` — remove the
   hook and its remaining tests; update the executor/policy docstrings.
4. `refactor(tools): hand every tool the turn state` — the uniform
   `loop_state` parameter on every `execute`, the manager's
   `loop_state=state` injection, the stateless `TodoWriteTool`,
   `enter_plan_mode`/`propose_plan` state writes, the factory
   simplification, the session's `_todos_snapshot` (replacing
   `_todo_state`), the session handler sync, the signature/import tests,
   and the tool/registry tests.  (Commits 1–3 leave the injection out;
   no tool accepts the keyword yet.)
5. `feat(agent): offer approve and run automatic` — the new choice
   level, the propose_plan rows, the loop's mode application, the web
   type/styling, and the prompt/loop/session tests.
6. `docs: record the ToolManager design` — this document and the design
   records.

# Turn-Scoped AgentLoopState

> **Revision — superseded by `docs/plans/agent-state.md`.**  The state is
> no longer per-turn or session-built.  `AgentState` (was
> `AgentLoopState`) is constructed and owned by `AgentLoop`, survives
> every turn, carries the gating mode, and notifies observers once per
> atomic update.  `AgentLoop.run()` no longer takes a state; it resets
> only the turn-scoped values (todos and `plan_entries`).  The session
> keeps no `_todos_snapshot`, no `next_pending_mode`, and no plan
> handlers — the loop emits `TodoUpdate`, and `SessionStateMachine`
> tracks only IDLE/RUNNING/FINISHED.  The per-turn model described below
> is superseded where it disagrees.

## Context

The static-prefix refactor made the system prompt and tool registry stable
for the whole conversation, but the live state they no longer carry — mode
and todos — is still split across the session layer:

- `AgentStateMachine` owns the mode and plan-pending flag.  It lives in
  `toddler/agent/` although only the session layer and front-ends use it,
  and it is cross-turn by nature (sticky PLAN, `/plan` arming the next
  turn, `IDLE`/`FINISHED`).
- `SessionManager` owns the todo list, the per-turn plan-entry counter, the
  request reminder, and the plan-switch warning.  The loop receives the
  last two as opaque callables, so the state that drives availability and
  request decoration is not modelled anywhere.
- Todos currently survive across turns.  That forced `_todos_cleared_for_plan`,
  the `cleared` line in the plan reminder, and a plan-specific
  warning/clear path for a list that a previous turn left behind.

This plan introduces a per-turn `AgentLoopState` and makes todos
turn-scoped.  It also moves the state machine to `session/`, where its
lifetime already belongs.

Decisions:

- `AgentLoopState` is the live state a single turn runs against: `mode`
  (`execute`/`plan` only), the todo list, and `plan_entries`.  It is
  created by `SessionManager.process_turn` after `begin_turn`, passed into
  `AgentLoop.run`, and read live by the loop.
- The session remains the only writer of `mode` during a turn, at the two
  points that already transition the machine (`enter_plan_mode`, approved
  proposal).  The todo tool remains the writer of the todo list.  The loop
  is a reader.
- Todos are turn-scoped: every turn starts with an empty list.  A finished,
  cancelled, or failed turn's list is not carried into the next request; if
  the user wants to continue, the model regenerates it from the transcript.
  Turn start emits one explicit empty `TodoUpdate` so live panels clear.
- The IDLE/FINISHED modes never enter `AgentLoopState`.  `begin_turn`
  resolves the turn to `EXECUTE` or `PLAN`; the machine keeps the
  cross-turn bookkeeping.
- The plan-switch warning becomes a generic turn-reset warning shown while
  unfinished todos are waiting at the prompt.  It is independent of the
  upcoming mode.
- `hello.todos` stays a display-only snapshot: an idle reconnect may see
  the last turn's list; the next turn start clears it.
- `ContextManager` owns request decoration: a new
  `request_messages(reminder)` compacts, returns a request-only copy, and
  appends the reminder.  It stays mode- and todo-agnostic — it receives
  the text, not the state.  Agents that want no reminders (a specialized
  explorer, say) simply call it without one, or use `get_messages()` for
  the raw buffer.  The reminder text comes from
  `AgentLoopState.request_reminder()`.

Non-goals: a `ToolManager` façade, moving availability into `tools/`, and
todo persistence.

## Lifetime model

> **Revision — session lifecycle, turn mode.**  The lifecycle refactor
> split the two questions the old `AgentStateMachine` answered:
>
> - **Lifecycle** is the session's: `SessionStateMachine` /
>   `SessionMode` track only `IDLE` / `RUNNING` / `FINISHED`.
> - **Mode** is the turn's: `AgentLoopState.mode` (`execute` / `plan`),
>   seeded at turn start from `SessionStateMachine.next_pending_mode`
>   and written by the control tools mid-turn.
>
> `next_pending_mode` is the cross-turn plan/execute intent.  A user
> command (`/plan`, `/mode plan|manual|auto`) sets it; the session
> writes the finished turn's mode back at turn end, which is what keeps
> an unapproved plan sticky across messages.  There are no PLAN/EXECUTE
> transitions on the machine, and no plan-specific flags.

> **Revision — turn-scoped todo list and tool-applied state.**  The
> ToolManager design (`docs/plans/tool-manager.md`) moved the live
> `TodoState` into the turn state: `AgentLoopState.todos` is a fresh
> list per turn, written by `todo_write`, and the session keeps only a
> display snapshot.  The state also carries the session's live
> `PermissionManager` as a write-through `permission_mode` property, and
> the control tools write the turn state themselves:
> `enter_plan_mode` sets `mode=PLAN` and increments `plan_entries`,
> `propose_plan` sets `mode=EXECUTE` after a successful validation.
> The loop's availability and decision checks go through
> `ToolManager`, and the executor keeps no availability hook — section
> 3's `unavailable_reason` closure is superseded by
> `ToolManager.execute`.  The table below reflects that end state; the
> sections after it are the earlier plan and are superseded where they
> disagree.

| State | Lifetime | Owner / writer |
|---|---|---|
| session lifecycle | run | `SessionStateMachine` |
| plan/execute intent | cross-turn | `SessionStateMachine.next_pending_mode` |
| live todo list | turn | `AgentLoopState.todos`, mutated by `todo_write` |
| todo display snapshot | session | `SessionManager._todos_snapshot` |
| `AgentLoopState.mode` | turn | session seeds it; control tools write it |
| `AgentLoopState.plan_entries` | turn | `enter_plan_mode`, on success |
| iteration, tokens, pending approval | run | `AgentLoop` locals |

The *object* is turn-scoped; the *values* it exposes have mixed
lifetimes, and every cross-turn value has a session owner:

- `mode` is the turn's live sub-mode, seeded from the cross-turn intent
  (`SessionStateMachine.next_pending_mode`) and written back at turn
  end.  The intent is what persists — an open plan or `/plan`
  survives — not this per-turn field.
- `permission_mode` (added by the ToolManager design) is a write-through
  reference to the session's `PermissionManager`; a turn never resets it.
- `todos` is the turn's live list.  An unfinished list is not carried
  into the next request; the model regenerates it from the last
  `todo_write` in the transcript if the user continues.  The session's
  snapshot is display-only and is cleared at the next turn start.
- `plan_entries` is turn-only.  A turn that starts in PLAN is seeded
  with 1 — it has already spent the turn's single plan cycle — so an
  approved plan cannot re-enter PLAN later in the same turn.

## 1. Move the state machine into `session/`

- `git mv toddler/agent/state_machine.py toddler/session/state_machine.py`.
  No code changes inside the module.
- Update imports:
  - `toddler/session/manager.py`: `from toddler.session.state_machine import ...`
  - `toddler/web/runners.py`
  - `tests/test_plan_mode.py`, `tests/test_web_ws.py`
  - `toddler/agent/tool_availability.py` only references the class in its
    docstring; update the text (no import).
- `toddler/agent/__init__.py` does not export it; nothing to remove.
- This is the move `docs/plans/refactor-session.md:225` already describes:
  cross-turn lifecycle belongs with the session.
- No cycle: the module imports only the standard library.

Commit on its own; behavior unchanged.

## 2. Add `toddler/agent/loop_state.py`

```python
"""The live state one agent turn runs against.

The system prompt and tool registry are static; this object carries what
changes while the loop runs.  The session creates it per turn, the session
writes the mode at transitions, and the todo tool writes the list; the
loop only reads it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from toddler.context.reminders import plan_mode_reminder, todo_reminder
from toddler.tools.base import MODE_PLAN
from toddler.tools.todo import TodoState, has_unfinished_todos

__all__ = ["AgentLoopState"]


@dataclass
class AgentLoopState:
    """Mode, todos, and plan entries for one turn.

    ``mode`` is always ``MODE_EXECUTE`` or ``MODE_PLAN`` — IDLE and
    FINISHED are cross-turn states and never reach the loop.  ``todos``
    is the session's shared :class:`TodoState`; its contents are reset by
    the session at the start of every turn.
    """

    mode: str
    todos: TodoState = field(default_factory=TodoState)
    plan_entries: int = 0

    @property
    def has_open_todos(self) -> bool:
        """Whether any item is pending or in progress."""
        return has_unfinished_todos(self.todos.items)

    @property
    def is_plan(self) -> bool:
        return self.mode == MODE_PLAN

    def request_reminder(self) -> str | None:
        """The request-only tail reminder for the current state."""
        if self.mode == MODE_PLAN:
            return plan_mode_reminder()
        items = self.todos.items
        return todo_reminder(items) if has_unfinished_todos(items) else None
```

- No session imports, so `agent/loop.py` can depend on it without an
  `agent -> session` edge.  `TodoState`/`TodoItem` come from `tools/`.
- `plan_mode_reminder()` loses its `cleared` argument (section 4).

## 3. Make availability state-based

### `toddler/agent/tool_availability.py`

- Constructor becomes `ToolAvailabilityPolicy(registry)` — the three
  callables (`mode_hint`, `has_open_todos`, `plan_entries`) are gone.
- `unavailable_reason(tool_name, state: AgentLoopState) -> str | None`:
  - unknown tool → `None`;
  - `state.mode` not in `tool.available_modes` → mode refusal;
  - `enter_plan_mode`: `state.plan_entries >= 1` → cycle refusal, then
    `state.has_open_todos` → open-todos refusal.
- Refusal texts are unchanged.

### `toddler/agent/loop.py`

- Constructor: remove `unavailable_reason` and `request_reminder`.
  Keep an optional `availability: ToolAvailabilityPolicy | None = None`
  for tests; default `ToolAvailabilityPolicy(tool_registry)`.
- `run(..., state: AgentLoopState | None = None)`:
  ```python
  state = state or AgentLoopState(mode=MODE_EXECUTE)
  ```
  A direct caller without a session still works.
- Per request: `messages = await self._ctx.request_messages(
  state.request_reminder())` — the loop no longer knows about reminders or
  copies; it asks the context for the request envelope.  The loop drops
  its `append_reminder` import.
- `_execute_tool_calls(..., state)`: the pre-gate check becomes
  `self._availability.unavailable_reason(call.tool_name, state)`.
  Evaluated per call, so a mid-batch `enter_plan_mode` is seen live.
- Update the loop docstring: the state, not callbacks, carries live
  mode/todo state.

### `toddler/tools/executor.py`

Keep the existing `unavailable_reason: Callable[[str], str | None] | None`
hook.  The session wires it to the current turn state (defense in depth);
the executor does not learn about `AgentLoopState`, which avoids a
`tools -> agent` import and a package cycle.

> **Superseded by `docs/plans/tool-manager.md`.**  The executor keeps no
> `unavailable_reason` hook at all.  The second check is
> `ToolManager.execute`, which has the turn state and enforces
> availability before ordering a checkpoint; `tools/` imports no agent
> module at runtime.

## 4. Move request decoration into the context manager

### `toddler/context/reminders.py`

- Move the whole module here from `toddler/agent/reminders.py`: the tags,
  `append_reminder`, and the text builders (`plan_mode_reminder`,
  `todo_reminder`).  Request decoration is context logic and belongs in one
  place; `toddler/agent/reminders.py` is deleted.
- Keep the layer free of a runtime `toddler.tools` import: importing any
  tool module runs the tools package `__init__`, which registers the whole
  catalog at import time.  Annotate `TodoItem` under `TYPE_CHECKING`; the
  reminder reads the marker off the item's own `TodoStatus.marker`, so no
  tools import is needed.  A subprocess test pins the invariant.
- `append_reminder` keeps its contract: return a new list, decorate the
  last message (last `tool_result` block or a user content block), never
  mutate the source.

### `toddler/context/manager.py`

```python
async def request_messages(
    self, reminder: str | None = None,
) -> list[Message]:
    """Return a request-ready copy of the buffer.

    Auto-compacts first, then decorates the last message with *reminder*.
    The buffer is never mutated: this is the list to send, not the list
    to persist.  A caller that wants no reminder — a specialized agent
    with its own prompt, say — omits it.
    """
    await self._auto_compact()
    return append_reminder(self._messages, reminder)
```

- `get_messages()` is unchanged: it returns the live buffer (still used by
  compaction tests and any caller that wants no envelope).  The two
  methods have deliberately different identity semantics; the distinct
  name is what makes that visible.
- `AgentLoop` calls `request_messages(state.request_reminder())` instead
  of `get_messages()` plus `append_reminder`.
- The method takes the built reminder, not the `AgentLoopState`: passing
  the state would make `context/` import `agent/` (or need a one-method
  Protocol).  The split is cleaner this way — the state owns what the
  reminder says, the context owns how a request is assembled.
- A context manager built for a different agent needs no flags: passing
  no reminder is the opt-out, and a subclass can override the builder
  without inheriting any state.

### Reminder builders

- `plan_mode_reminder()` takes no arguments and no longer emits the
  "previous todo list was cleared" lines; `todo_reminder(items)` is
  unchanged apart from its new home.
- `AgentLoopState.request_reminder()` imports both from
  `toddler.context.reminders`; the state owns *when* a reminder is sent,
  the context owns *what it says and how it is attached*.

### `toddler/session/manager.py`

- Delete `_request_reminder` and `_todos_cleared_for_plan`.
- Remove the reset/clear block that currently runs only in PLAN.
- Keep the plan-mode MANUAL pin and the state transitions.

## 5. Turn start: reset, state, and warning

### `SessionManager.process_turn`

After `begin_turn` and before `_run_phase`:

```python
# Todos belong to one turn.  Clear the previous turn's list (if any)
# and tell the front-ends; TodoState.reset() clears its emitted
# snapshot, so the explicit empty update is what removes the panel.
had_todos = bool(self._todo_state.items)
self._todo_state.reset()
if had_todos:
    yield TodoUpdate(items=())

self._loop_state = AgentLoopState(
    mode=self._sm.get_mode_hint(),
    todos=self._todo_state,
    plan_entries=int(self._sm.is_plan),
)
```

- Remove `self._plan_entries = int(self._sm.is_plan)`.
- `_run_phase` passes `state=self._loop_state` to `agent.run`.
- Clear `self._loop_state = None` in a `finally` when the turn ends, so
  the executor's closure cannot judge a direct call against a stale turn.
- The reset runs for every turn, not just PLAN.  Slash commands, `/mode`,
  reconnects, and empty input never reach `process_turn` and never clear.

### Mode and entry updates

- `_enter_plan_mode`: after a successful transition, set
  `self._loop_state.mode = MODE_PLAN` (guarded for `None`) and increment
  `self._loop_state.plan_entries`; then pin MANUAL.
- `_arm_execution`: after the transition, set
  `self._loop_state.mode = MODE_EXECUTE`.
- The machine remains the cross-turn authority; these two writes keep the
  turn state in sync at the same handoff that already exists.

> **Superseded by `docs/plans/tool-manager.md`.**  The control tools write
> the turn state themselves (`enter_plan_mode`: PLAN + one entry;
> approved `propose_plan`: EXECUTE), so these handlers only transition
> the cross-turn machine.  The session keeps no `_loop_state` field: the
> turn state is a local created in `process_turn` and passed to
> `agent.run(state=...)`, and `_todos_snapshot` is the only cross-turn
> todo value.

### Generalized warning

- Replace `plan_todo_warning` / `plan_todo_warning_for` with:
  ```python
  @property
  def todo_reset_warning(self) -> bool:
      return has_unfinished_todos(self._todo_state.items)
  ```
  It is mode-independent: any next message starts a new turn and clears
  the list.
- Rename `PLAN_TODO_WARNING` to `TODO_RESET_WARNING` with text:
  "Unfinished todos will be cleared when your next message starts a turn."
- CLI: print it above the prompt when the property is true; the one-shot
  prints the same text as a notice (no `force_plan` argument).
- Web: compute `todoResetWarning` in `App.vue` as
  `!state.busy && state.todos.some(item => item.status !== 'completed')`;
  rename the prop through `ConsoleDock.vue` and
  `ConsoleDockInputBar.vue`, and the banner class to
  `.input-bar-todo-warning`.
- `inPlan` stays for the pill and is no longer part of the warning.
- `hello.todos` keeps reporting `session_mgr.todos`: between turns it is
  the display-only snapshot of the last turn; the next turn-start empty
  frame clears every connected client.

## 6. Tests

Update:
- `tests/test_plan_mode.py`
  - moves the state-machine import to `toddler.session.state_machine`;
  - `test_plan_turn_clears_unfinished_todos_and_says_so` becomes
    `test_a_new_turn_starts_with_no_todos`: create todos in turn 1, start
    turn 2 in EXECUTE, assert exactly one `TodoUpdate(items=())`, an empty
    list, and no todo reminder on the first request; the reminder no longer
    mentions a clear;
  - `test_a_sticky_plan_clears_on_its_first_input` folds into the same
    generic behavior (a sticky PLAN turn also starts empty);
  - `test_plan_todo_warning_truth_table` becomes
    `test_todo_reset_warning_truth_table`: true for pending/in-progress,
    false for empty/all-completed, and independent of plan mode;
  - `test_slash_commands_do_not_clear_todos` stays;
  - reminder tests remain for within-turn `todo_write`.
- `tests/test_agent_loop.py`
  - remove the callable-injection tests; replace the pre-gate test with a
    registry tool declaring `available_modes={MODE_PLAN}` and a
    `state=AgentLoopState(mode=MODE_EXECUTE)`: refused, no pause, not
    executed;
  - replace the reminder test with a state carrying unfinished todos:
    the request's last message carries the reminder, the buffer does not;
  - a default `run()` without a state still works;
  - move the `append_reminder` unit tests out to the context tests.
- New `tests/test_context_request.py`:
  - `request_messages()` with no reminder returns a copy, not the buffer;
  - with a reminder, the last tool-result block / user content block is
    decorated and the source message is untouched;
  - `request_messages` auto-compacts first (a long buffer is folded before
    decoration);
  - the decorated list is never reachable through `messages` or
    `new_messages`.
- New `tests/test_agent_loop_state.py`: reminder selection (PLAN always,
  EXECUTE only with unfinished todos), `has_open_todos`, `is_plan`.
- `tests/test_tool_availability.py`: build states instead of closures;
  re-run the mode cap/open-todo/order matrix; executor tests unchanged.
- `tests/test_web_ws.py`: move the state-machine import; keep the
  display-snapshot assertion; add that a new turn broadcasts the empty
  `todo_update` and clears the transcript-side list.
- `tests/test_renderer.py` / `tests/test_web_events.py`: the empty update
  behavior is already covered; keep it.
- `tests/test_dummy_provider.py`, `tests/test_registry.py`,
  `tests/test_context_mode.py`, `tests/test_compact_command.py`: no
  behavior change.

## 7. Docs

- Add this document.
- `docs/plans/static-prefix-caching.md`: move the state-machine path to
  `session/`; replace the PLAN-with-unfinished-todos warning/clear
  section with the generic turn-reset rule; drop `_todos_cleared_for_plan`
  and the `cleared` reminder line; note that the first request of an
  EXECUTE turn never carries the previous turn's todos.
- `docs/plans/tool-driven-plan-mode.md`: note the state-machine move,
  turn-scoped todos, and the per-turn plan-entry counter now living in
  `AgentLoopState`.
- Keep the reminder invariant explicit: request-only, appended to the last
  message, never persisted.

## 8. Edge cases

- **Cancelled/failed turn:** the list stays visible as the idle display
  snapshot; the next turn start clears it and emits an empty update.
- **All-completed list:** no warning, but the next turn start still clears
  it (the panel update is emitted whenever the list was non-empty).
- **Sticky PLAN:** the turn starts in PLAN with an empty list and
  `plan_entries=1`; `enter_plan_mode` is refused, `propose_plan` is
  allowed.
- **Approval mid-turn:** `_arm_execution` flips the turn state to EXECUTE;
  the next request allows `todo_write` and refuses `propose_plan`.
- **Plan entry cap:** `plan_entries` starts at 1 for a PLAN turn and is
  incremented on a successful model entry; clearing todos cannot reset it.
- **Same-batch transition:** availability is read per call, so a
  `todo_write` after `enter_plan_mode` in the same assistant message is
  refused with the PLAN-mode reason.
- **Turn-start empty update:** `TodoState.reset()` clears `_last_emitted`,
  so the explicit `TodoUpdate(items=())` is required; relying on
  `take_update()` would emit nothing.
- **Reconnect while idle:** `hello.todos` shows the last turn's list; after
  the next turn starts, clients receive the empty update and a reconnect
  sees `[]`.
- **Slash commands:** `/plan`, `/mode`, `/compact` never start a turn and
  never clear; the generic warning remains visible while the list waits.
- **One-shot:** prints the warning notice, then the turn start clears.
- **Direct loop calls:** `run()` without a state uses a fresh EXECUTE
  state, so existing tests and direct constructions keep working.
- **Executor defense in depth:** the session closure reads the current
  `_loop_state`; outside a turn it allows (no calls are made there).
- **Request copies:** `request_messages()` always returns a new list;
  `get_messages()` keeps returning the live buffer.  A caller must never
  append to the decorated list expecting persistence — that is why the
  method is separate.
- **Specialized agents:** a context manager for an explorer (different
  system prompt, no reminders) needs no flag or state type; it calls
  `request_messages()` without a reminder or `get_messages()` directly.
- **No runtime tools import in `context/`:** the reminder builders live
  in `context/reminders.py` but annotate `TodoItem` only under
  `TYPE_CHECKING` and read the marker off the item's own
  `TodoStatus.marker`.  A plain `toddler.tools.todo` import would run the
  tools package `__init__` and register the whole catalog at import time —
  the coupling the prompt builder already avoids.

## 9. Verification

```bash
cd /Users/jiaxiao/PycharmProjects/playground/agents/coding

.venv/bin/ruff check toddler tests

.venv/bin/python -m pytest -q \
  tests/test_agent_loop.py tests/test_agent_loop_state.py \
  tests/test_context_request.py tests/test_plan_mode.py \
  tests/test_tool_availability.py tests/test_tools_todo.py \
  tests/test_web_ws.py tests/test_web_events.py \
  tests/test_renderer.py tests/test_dummy_provider.py

.venv/bin/python -m pytest -q

cd website && npm run build
```

Expected: every suite green; the web banner appears only while idle with
unfinished todos; a new turn clears the panel and the first request has no
todo reminder; no `<system-reminder>` text reaches storage.  The interactive
plan flows still require a TTY at the approval gate (unchanged).

## 10. Commit order

1. `refactor(session): move the agent state machine into session` — the
   move plus import/doc updates.
2. `refactor(agent): track turn state in AgentLoopState` — the state class,
   state-based availability, loop wiring, `ContextManager.request_messages`
   and the reminder module move, turn-start reset, the renamed warning
   property and text, the CLI consumer (required when the old name
   disappears), and all affected tests.
3. `feat(web): generalize the todo reset warning` — the App/Dock/InputBar
   prop and banner rename, plus the design-record updates.

Each commit keeps the suite green; the web keeps its plan-only banner for
one commit between 2 and 3, which is a UI-only difference.

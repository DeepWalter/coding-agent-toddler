# Static Prefix, Tail Reminders, Static Tool Registry

> **Revision — agent-owned state.**  The session no longer constructs a
> per-turn state or keeps a todo display snapshot: `AgentLoop` owns a
> long-lived `AgentState`, resets the turn-scoped values inside
> `run()`, and emits `TodoUpdate` itself.  The registry, the static
> system prompt, and the prefix-cache invariant this document
> establishes are unchanged.  See `docs/plans/agent-state.md`.

## Context

DeepSeek caches input prefixes from token 0 and serializes the `tools`
parameter into the leading system prompt as plain text. Today toddler changes
that prefix in three ways:

- `ContextManager.set_mode()` rebuilds the leading system message on every
  plan entry/approval (`context/manager.py:237-260`, called from
  `session/manager.py:515,862,914`).
- `SessionManager` registers/deregisters `enter_plan_mode`, `propose_plan`,
  and `todo_write` as the mode changes (`session/manager.py:831-965`), so the
  serialized tools block changes too.
- `ContextManager.compact()` swaps in a shorter compact system prompt.

Any of them invalidates the whole conversation cache behind it: every message
is re-prefilled at the cache-miss rate. The fix removes all three: one
byte-stable system prompt + one byte-stable tool list per conversation, the
same prompt retained across compaction, and dynamic mode/todo guidance
appended to the tail.

User decisions:
- Static prompt documents both modes; no mode parameter anywhere.
- All 15 tools always registered. Only the three session tools are
  mode-restricted; mutating file/shell/git tools stay registered and remain
  MANUAL-gated in PLAN.
- Reminders are request-only (never persisted) and attach to the final
  message of each request — the user input at turn start, or the last tool
  result afterwards. This closes the sticky-plan first-call gap.
- The system prompt is fixed for the life of a conversation: compaction never
  swaps it (only messages are folded).
- `enter_plan_mode` has two guards: a hard per-turn cap (one successful
  entry) and the unfinished-todo rule. Both must pass; the counter cannot be
  bypassed by clearing todos.
- The todo reminder is injected only while at least one item is `pending` or
  `in_progress`; an all-completed list produces no reminder.
- A user-initiated switch to PLAN with unfinished todos warns above the input
  dock; the next turn-starting input clears the list. Model-initiated entry
  is already refused by the guard.

## 0. Design record

This document is the design record for the refactor, alongside
`docs/plans/tool-driven-plan-mode.md`. Keep it in sync with any decisions
made during implementation.

## 1. Static system prompt

### `toddler/context/builder.py`
- Delete `_EXECUTING_INSTRUCTIONS`, `_PLAN_INSTRUCTIONS`, `_COMPACT_PERSONA`,
  `_COMPACT_EXECUTING`, `_COMPACT_PLAN`, `_MODE_INSTRUCTIONS`,
  `_COMPACT_MODE_INSTRUCTIONS`, `_mode_instructions()`,
  `_compact_mode_instructions()`, `mode_instructions()`,
  `compact_mode_instructions()`, `build_compact()`, and the builder's compact
  cache fields/accessors. If `PersistentMemory.compact_prompt_section` and
  `ProjectMapper.build_compact_map` have no other callers (verify), remove
  them too.
- New signature:
  ```python
  def build(self, *, prior_conversation_summaries: list[str] | None = None) -> str
  ```
- Add module constants used by both the text and a drift test:
  ```python
  _EXECUTE_ONLY_TOOLS = ("enter_plan_mode", "todo_write")
  _PLAN_ONLY_TOOLS = ("propose_plan",)
  ```
- Replace the mode section with one stable section, e.g.:

```text
## Operating Modes

This session has two modes. A <system-reminder> appended to the last message
of a request names the current mode and any live todo list; the most recent
one is authoritative. Treat it as current state, not as earlier conversation.

### EXECUTE
Make changes to accomplish the user's request. Read files to understand
context, then edit, run commands, or search as needed. Be concise and
direct. For multi-step work, maintain a todo list with todo_write and keep
it current. Before you start changing files, if the task turns out to be
larger than it first looked — multiple files, design decisions the user
should approve, or unclear requirements — call enter_plan_mode. The turn
becomes research-only so you can investigate and propose a plan. The switch
is available once per turn, before the first change, and only while the todo
list has no unfinished items — finish or clear the list first.

### PLAN (Research)
RESEARCH only. DO NOT make any changes to files or run mutating commands.
Your goal is to understand the codebase and gather enough information to
write a concrete, actionable plan. Read relevant files; search for patterns
and usages; note which files need modification and why. When you have
enough context, call propose_plan with the complete plan as markdown. Do
not write the plan as prose or stop to ask in text — the user decides on
it there.

### Tool availability by mode
Every tool is registered in both modes; the mode restricts when a tool may
be called. A refused call will not run — read the reason and change course
rather than repeating it unchanged. Mode-restricted calls are refused; other
sensitive calls may ask for approval.
- EXECUTE only: enter_plan_mode (once per turn; before the first change; and
  only when the todo list is empty or every item is completed), todo_write.
- PLAN only: propose_plan.
- Every other tool is available in both modes. In PLAN, do not call the
  mutating ones (write_file, edit_file, git_commit, git_branch, mutating
  shell commands) even though they remain registered: the turn is
  read-only.
```

  There is no compact variant: the same prompt is used for the whole
  conversation, including after compaction. Do not import `toddler.tools` in
  the builder (it registers the whole catalog at import time).

### `toddler/context/manager.py`
- Delete `_mode` and `set_mode()` entirely.
- Add `self._prompt_stale: bool = True`; `load()` sets it `True`.
- `prepare_turn(user_input)`:
  - empty buffer → build `Message.system(...)` with
    `prior_conversation_summaries=self._prior_titles`;
  - non-empty and stale → `_replace_system_messages(build(...))`;
  - then append the user message. Set `_prompt_stale = False` after a build.
- `compact()` folds the message list but leaves the leading system message
  untouched. If `_prompt_stale` is set (a reloaded conversation compacted
  before its first turn), refresh it with `build(...)` first; otherwise do
  not replace it.

### `toddler/session/state_machine.py`
- Delete dead `get_system_prompt_extension()`.
- Keep `get_mode_hint()` (returns `"execute"`/`"plan"`); update its docstring
  to say the availability policy consumes it.
- The module moved here from `toddler/agent/` in the follow-up refactor
  (`docs/plans/agent-loop-state.md`): it is cross-turn state, like the
  session manager that owns it.

### `toddler/session/manager.py`
- Remove the three `self._ctx.set_mode(self._sm.get_mode_hint())` calls.
- Update comments/docstrings that describe the old mode-specific prompt: the
  builder's module/class docstrings and `build()`,
  `ContextManager.prepare_turn`/`load()`, `AgentLoop.run()` ("the context
  already carries the phase's prompt mode"), and `SessionManager.process_turn`
  (the `set_mode` comment).

## 2. Static tool registry

### `toddler/tools/base.py`
- Add constants and a declaration:
  ```python
  MODE_EXECUTE = "execute"
  MODE_PLAN = "plan"
  ALL_MODES = frozenset({MODE_EXECUTE, MODE_PLAN})

  class BaseTool:
      available_modes: frozenset[str] = ALL_MODES
  ```
- Remove `in_default_registry` and its docstring, plus the remaining
  references in `toddler/tools/registry.py`'s catalog comment and the
  factory/module docstrings in `toddler/tools/__init__.py`.

### `toddler/tools/plan.py`, `toddler/tools/todo.py`
- `EnterPlanModeTool.available_modes = frozenset({MODE_EXECUTE})`
- `ProposePlanTool.available_modes = frozenset({MODE_PLAN})`
- `TodoWriteTool.available_modes = frozenset({MODE_EXECUTE})`
- Add one stable availability sentence to each description (they are part of
  the cached tools block, so wording changes are one-time):
  - `enter_plan_mode`: "Available in EXECUTE mode only, once per turn, before
    the first change, and only while the todo list has no unfinished items."
  - `todo_write`: "Available in EXECUTE mode only."
  - `propose_plan`: "Available in PLAN mode only."
- Remove `in_default_registry` from all three.

### `toddler/tools/__init__.py`
- `create_default_registry(*, scope_policy=None, todo_state=None)` registers
  **every** catalog tool in catalog order, no filtering. Special-case the
  stateful tool:
  ```python
  tool = (
      TodoWriteTool(todo_state, scope_policy=scope_policy)
      if isinstance(definition, TodoWriteTool)
      else type(definition)(scope_policy=scope_policy)
  )
  ```
- Update the docstring; pin the 15-tool order in a test:
  `read_file, write_file, edit_file, git_status, git_diff, git_log,
  git_commit, git_branch, enter_plan_mode, propose_plan, ask_user, grep,
  glob, shell, todo_write`.

### `toddler/session/manager.py`
- Pass `todo_state=self._todo_state` to the factory.
- Delete `_activate_plan_entry_tool`, `_deactivate_plan_entry_tool`,
  `_activate_plan_exploration`, `_deactivate_plan_exploration`,
  `_activate_todo_tools`, `_deactivate_todo_tools`, and every call
  (`process_turn` arming, the `finally` cleanup, `_arm_plan_phase`,
  `_arm_execution`, `_finish_proposal`).

## 3. Tool availability policy and enforcement

### New `toddler/agent/tool_availability.py`
```python
MAX_PLAN_ENTRIES_PER_TURN = 1

class ToolAvailabilityPolicy:
    def __init__(
        self, registry: ToolRegistry, *,
        mode_hint: Callable[[], str],        # AgentStateMachine.get_mode_hint
        has_open_todos: Callable[[], bool],  # any pending/in_progress item
        plan_entries: Callable[[], int],     # successful entries this turn
    ) -> None: ...

    def unavailable_reason(self, tool_name: str) -> str | None: ...
```
- Unknown tool → `None` (the executor keeps its "Unknown tool" path).
- Static rule: `mode_hint()` not in `tool.available_modes` → mode-specific
  refusal naming the tool and the current mode.
- Dynamic rules for `enter_plan_mode`, checked in this order:
  1. `plan_entries() >= MAX_PLAN_ENTRIES_PER_TURN` → one-cycle refusal. This
     replaces today's deregistration trick with a hard per-turn cap; clearing
     todos does not bypass it.
  2. `has_open_todos()` → work-in-progress refusal telling the model to
     finish the list or clear it with `todo_write([])` before planning.
- Only `enter_plan_mode` is capped. `propose_plan` stays available in PLAN
  after a denial/feedback so the model can revise and re-propose; approval is
  what moves the turn to EXECUTE.
- Only mode, the entry cap, and unfinished todos are enforced. "Before the
  first change" remains prompt guidance; the policy does not track edits.
- Refusal texts should name both modes and the corrective action, e.g.:
  - propose_plan in EXECUTE: "propose_plan is not available in EXECUTE mode.
    It can only be called while researching in PLAN mode; continue the task
    or call enter_plan_mode first."
  - todo_write in PLAN: "todo_write is not available in PLAN mode. Research
    with read/search tools and call propose_plan when ready; todo_write
    becomes available after the plan is approved."
  - enter_plan_mode after this turn's cycle: "enter_plan_mode is not
    available: this turn has already used its plan cycle. Continue in
    EXECUTE mode."
  - enter_plan_mode with open todos: "enter_plan_mode is not available while
    the todo list has unfinished items. Finish them, or clear the list with
    todo_write([]), before planning."

### `toddler/agent/loop.py`
- `AgentLoop.__init__` gains keyword-only
  `unavailable_reason: Callable[[str], str | None] | None = None` and
  `request_reminder: Callable[[], str | None] | None = None` (both default
  `None` so existing constructions/tests keep working).
- In `_execute_tool_calls`, immediately after yielding `ToolCallStart` and
  **before** `_decision_for`:
  ```python
  reason = self._unavailable_reason(call.tool_name) if ... else None
  if reason is not None:
      result = ToolResult(tool_id=call.tool_id, tool_name=call.tool_name,
                          success=False, output="", error=reason)
      effect = _CallEffect.CONTINUE
  else:
      ... existing verdict / pause / execute path ...
  ```
  This ordering matters: an unavailable `propose_plan` (INTERACT) must never
  open an approval card in EXECUTE mode. Refusals continue the turn and still
  produce a `ToolCallEnd` + failed tool-result block.
- Update the loop comment that says tools are rebuilt for mid-run swaps.

### `toddler/tools/executor.py`
- Add keyword-only `unavailable_reason: Callable[[str], str | None] | None =
  None`; after the unknown-tool lookup and before the checkpoint, return the
  same corrective `ToolResult` when unavailable. Defense in depth only.
- Update the class docstring: it now enforces availability, not permissions.

> **Superseded by `docs/plans/tool-manager.md`.**  The executor has no
> availability hook; `ToolManager.execute` performs the defense-in-depth
> check over the same turn state before ordering a checkpoint.

### `toddler/session/manager.py`
- Build `ToolAvailabilityPolicy(self._registry)`; pass it to `AgentLoop` and
  wire the executor's defense-in-depth hook to the current turn state.
- `process_turn`: after `begin_turn`, reset the todo list (turn-scoped, see
  the follow-up design) and create the turn's `AgentLoopState` with the
  starting mode, the shared todo list, and `plan_entries =
  int(self._sm.is_plan)`; if PLAN, only
  `self.set_permission_mode(PermissionMode.MANUAL)` (rename
  `_arm_plan_phase` → `_pin_manual_for_plan`).
- `_enter_plan_mode`: on a successful transition, set the turn state's mode
  to PLAN and increment its `plan_entries`; pin MANUAL; no prompt or registry
  work.
- `_arm_execution`: transition and set the turn state's mode to EXECUTE.
- `_finish_proposal`: call `_arm_execution()` only.
- `agent` property passes the availability policy.

## 4. Request-only tail reminders

### `toddler/context/reminders.py`

The follow-up refactor moved the whole module into the context layer: the
tags, the mechanics, and the text builders are all request decoration.

```python
REMINDER_OPEN = "<system-reminder>"
REMINDER_CLOSE = "</system-reminder>"

def plan_mode_reminder() -> str: ...
def todo_reminder(items: Sequence[TodoItem]) -> str: ...
def append_reminder(messages: Sequence[Message], reminder: str | None) -> list[Message]: ...
```

The module must not import `toddler.tools` at runtime: importing any tool
module runs the tools package `__init__`, which registers the whole catalog
at import time.  `TodoItem` is therefore a `TYPE_CHECKING` annotation only,
and the marker is a property of the item's own `TodoStatus`
(`TodoStatus.marker`) rather than a mapping imported into `context/`.  A
subprocess test pins the invariant.

- Plan reminder text (there is no `cleared` line any more — todos are
  turn-scoped, so a plan turn always starts empty):
  ```text
  <system-reminder>
  Current mode: PLAN — research only. Do not modify files or run mutating
  commands. Use read/search tools; when you have enough context, call
  propose_plan with the complete plan. enter_plan_mode and todo_write are
  unavailable in PLAN.
  </system-reminder>
  ```
- Todo reminder text (one line per item, status marker + content):
  ```text
  <system-reminder>
  Current mode: EXECUTE. Todo list:
  - [x] completed item
  - [>] in-progress item
  - [ ] pending item
  Keep it current with todo_write; mark an item completed as soon as it is done.
  </system-reminder>
  ```
  `TodoItem` comes from `toddler/tools/todo.py` under `TYPE_CHECKING`.
- `append_reminder` must:
  - return a new list and never mutate the context buffer;
  - `role == "tool"`: pick the last `tool_result` block, rebuild it with
    `dataclasses.replace(block, tool_result_content=f"{old}\n\n{reminder}")`,
    rebuild the message with the new block list, and leave every other
    message untouched;
  - a `role == "tool"` message with no `tool_result` block: log and return
    unchanged;
  - `role == "user"`: copy the message and append a
    `MessageBlock.content_block(f"\n\n{reminder}")`; the provider concatenates
    content blocks, so the wire content is the user's text followed by the
    tag. This covers the first request of every turn, including a resumed
    plan and an execute turn with live todos;
  - `assistant`/`system` last: log and return unchanged (unreachable before a
    request);
  - append, never prepend — prefix markers stay at the start.

### `toddler/agent/loop.py`
- Each request asks the context for the envelope:
  ```python
  request_messages = await self._ctx.request_messages(
      state.request_reminder(),
  )
  ```
  `ContextManager.request_messages()` auto-compacts, then appends the
  reminder to a copy of the last message and returns it.  `get_messages()`
  stays the raw live buffer.  The decorated list never reaches
  `new_messages`/SQLite/transcripts.

### `toddler/session/manager.py`
- Add a shared predicate in `toddler/tools/todo.py`:
  ```python
  def has_unfinished_todos(items: Sequence[TodoItem]) -> bool:
      return any(i.status != TodoStatus.COMPLETED for i in items)
  ```
  The availability policy, the todo reminder, and the reset warning all use
  it.
- The reminder text is a method on the turn's `AgentLoopState` (see
  `docs/plans/agent-loop-state.md`): PLAN always returns the plan reminder;
  EXECUTE returns the todo reminder only while an item is unfinished.

### Why the last message
Attaching to whatever ends the request — user input at turn start, last tool
result afterwards — means every LLM call carries live mode/todo state. This
matters for a sticky plan resumed by a new user message, and for a todo
reminder after a mid-turn `todo_write`; tool-results-only would leave the
first call of a turn blind.  The reminder stays request-local, so nothing
accumulates in history or storage.  Todos are turn-scoped, so the first
request of an EXECUTE turn never carries the previous turn's list.

### Dummy provider compatibility
`toddler/llm/_async_openai.py` dispatches user inputs by exact equality
(`content == "plan"`, `"plan mode"`, ...). Once the reminder rides the user
message, add:

```python
def _strip_reminder(content: str) -> str:
    return content.split("\n\n<system-reminder>", 1)[0]
```

and apply it to the last user message's content in `_build_chunks` before the
equality chain. Tool-result dispatch already uses `startswith`, so appending
there is safe.

### Persistence of mode and todo state (not in this refactor)
Mode and todos stay in memory; reminders are derived per request, so nothing
needs storing for caching. If resumption continuity is wanted later, store
them on the `Conversation` row — never as synthetic messages, which would
enter the prompt and invalidate the prefix on every state change:

- `todos`: cheap to persist as JSON. Restore into `TodoState` in
  `_activate_context` and emit one `TodoUpdate` so the CLI/web show the list
  again.
- `mode`: only if an open plan should survive a restart or conversation
  switch. That conflicts with the current "clear plan mode on conversation
  switch" rule; a restored PLAN would also have to re-pin MANUAL and pass the
  sticky-plan tests. Keep plan mode live-only here.

**Reconstruction instead of persistence (partial).** The transcript can restore
some of this without a new column:

- **Todos — yes, exactly.** `todo_write` always carries the complete list, so
  scan the loaded messages for the last `todo_write` `tool_use`, match its
  `tool_result` by `tool_id`, and `parse_todos` its arguments when the result
  is not an error (`is_error` is persisted — `session/storage.py:496-497`).
  Invalid, cancelled, and never-executed calls are skipped. Caveat: compaction
  keeps only the last 12 messages plus a summary, so the deciding call may no
  longer be present.
- **Mode — only partially.** A successful `enter_plan_mode` result means PLAN;
  an approved `propose_plan` ack means EXECUTE; a denied/feedback proposal
  leaves PLAN open. But a forced `/plan` turn has no tool call to replay, and
  `/mode manual|auto` leaves no message at all; conversation switches also
  deliberately clear the plan. Replay cannot be authoritative.

Recommendation: if continuity matters, reconstruct the todo list on load (or
persist it, which is simpler and survives compaction); keep mode live-only
unless an open plan must survive, in which case persist it explicitly rather
than infer it. Reconstruction happens before the first request and has no
cache impact.

### Turn-scoped todos (reset + warning)

The follow-up refactor made todos belong to one turn.  `todo_write` stays a
live progress record within a turn; across turns, the list is only a
display snapshot.

- **Reset**: every `SessionManager.process_turn` starts by clearing the
  previous turn's display snapshot (if any), after `begin_turn` and before
  `_run_phase`:
  ```python
  had_todos = bool(self._todos_snapshot)
  self._todos_snapshot = ()
  if had_todos:
      yield TodoUpdate(items=())
  ```
  The live list is `turn_state.todos`, a fresh `TodoState` per turn; the
  snapshot is display-only.  The explicit `TodoUpdate(items=())` is what
  removes the panel.  The reset runs for every turn, not just PLAN.
- **What clears**: only a real user message that starts a turn. Slash
  commands (`/mode`, `/compact`, `/quit`), mode toggles, reconnects, and
  empty input never reach the reset.
- **Warning**: `SessionManager.todo_reset_warning` is true whenever the list
  has an unfinished item — independent of mode.  It is state-derived, not a
  one-shot event, so it survives reconnects.
  - CLI: printed above the REPL prompt; a one-shot prints a notice.
  - Web: a banner above the input in `ConsoleDockInputBar.vue` (plumbed from
    `ConsoleDock.vue`), driven by the console store's todo list while idle.
    `hello` and `todo_update` carry the todos, so no new wire field is
    required.
  - Text: "Unfinished todos will be cleared when your next message starts a
    turn."
- **All-completed / empty lists**: no warning, but a non-empty list is still
  cleared (and the empty frame emitted) at the next turn start.  No todo
  reminder is ever sent for an all-completed list.
- **Model-initiated entry**: `enter_plan_mode` is refused while todos are
  unfinished; the model may clear with `todo_write([])` and retry.  A refused
  entry does not increment the turn state's `plan_entries`.
- **Mid-turn switches**: the web blocks PLAN while busy; make the CLI match.
- **Persistence**: mode and todos are in memory today, so a restart drops
  both.  If they are persisted later, derive the warning on load and keep
  the first-input reset.

### ToolManager (revision)

The follow-up `docs/plans/tool-manager.md` refactor replaced the loop's
five tool collaborators with one manager and moved the state writes into
the tools.  The cache invariant is unchanged.

- `SessionManager` builds one `ToolManager` over one registry; the loop
  takes the serialized schemas and every decision from it.  One registry
  object, one serialized tool list per conversation.
- Availability is per call and never a registry change: the loop's
  pre-gate check and `ToolManager.execute`'s defense-in-depth check both
  read the live turn state.  The executor has no availability hook.
- The control tools write the turn state: `enter_plan_mode` sets PLAN and
  increments `plan_entries`; an approved `propose_plan` sets EXECUTE after
  validation; `todo_write` replaces `turn_state.todos`.  The session no
  longer infers the plan mode change from `ToolCallEnd` events; those
  handlers only sync the cross-turn machine.
- `AgentLoopState` carries the session's `PermissionManager`
  (write-through `permission_mode`).  "Approve and run automatic" is
  `ChoiceLevel.APPROVE_AUTO`; the loop sets AUTO after the approved call
  succeeds.
- The live todo list is `turn_state.todos`, fresh per turn; the session
  keeps only `_todos_snapshot` for `hello.todos`, `todo_reset_warning`,
  and the turn-start empty frame.

## 5. Tests

Update:
- `tests/test_context_mode.py`: replace `set_mode` tests with static-prompt
  tests — documents both modes and the tool table; byte-identical across
  repeated builds; prompt built once per conversation and not rebuilt
  between turns; reload rebuilds the stale stored prompt; compaction leaves
  the system message unchanged; no `set_mode` API.
- `tests/test_plan_mode.py`: assert all 15 tools in identical order on every
  request; one distinct system prompt across enter/approval; same-batch
  `todo_write` after `enter_plan_mode` now returns the PLAN-mode refusal, not
  "Unknown tool"; `propose_plan` in EXECUTE refused with no `AgentPaused`;
  `enter_plan_mode` refused in PLAN, while any todo is pending or
  in_progress, and once this turn's single entry is spent; clearing todos
  does not reset the counter; allowed with an empty or all-completed list
  before the first entry; the first request of a plan turn carries the
  reminder on the user-message copy; an execute turn with todos does too;
  plan reminder on the request after a tool result; todo reminder after
  `todo_write`; the closing reminder tag absent from `ctx.messages` and
  storage (the static prompt names the opening tag in prose, so the close
  tag is the leak sentinel);
  `todo_reset_warning` true for pending/in_progress and false for
  all-completed/empty, independent of mode; a new turn yields exactly one
  `TodoUpdate(items=())` and its first request carries no todo reminder; a
  sticky PLAN turn also starts empty; `/mode auto` and other slash commands
  do not clear; a refused `enter_plan_mode` leaves the state's
  `plan_entries` at 0; the counter resets on the next turn; a
  denied/feedback proposal leaves `propose_plan` available for a corrected
  re-proposal; an all-completed todo list produces no todo reminder.
- `tests/test_tools_todo.py`: `has_unfinished_todos` truth table (pending,
  in_progress, completed, empty).
- `tests/test_renderer.py` / `tests/test_web_ws.py` / `tests/test_web_events.py`:
  the CLI warning line clears the todo panel on `TodoUpdate(items=())`; the
  web payload carries enough state for the banner and the empty
  `todo_update` removes it.
- `tests/test_compact_command.py`: compaction keeps the full system prompt
  (same object/content) and only swaps the message body; update the expected
  buffer shape and the persistence/reload assertions.
- `tests/test_registry.py`: `BUILTIN_NAMES == CATALOG_NAMES` (all 15), exact
  order, factory shares a passed `TodoState`; delete opt-out/filter tests.
  Also rewrite `test_hidden_is_not_the_same_question_as_not_default`:
  `todo_write` is hidden but now shipped. Update the `CATALOG_NAMES` /
  `BUILTIN_NAMES` comments.
- `tests/test_tools_todo.py`, `test_tools_enter_plan_mode.py`,
  `test_tools_propose_plan.py`, `test_tools_question.py`: replace
  `in_default_registry` assertions with `available_modes`; assert the
  availability sentence in descriptions.
- `tests/test_call_description.py`: simplify `_every_tool()` to
  `create_default_registry().list_all()` (now includes the session tools).
- `tests/test_agent_loop.py`: add `append_reminder` unit tests (tool-result
  tail, user-message tail, multiple blocks, no mutation of the source) and a
  pre-gate refusal test with an injected `unavailable_reason` (no pause,
  executor not called). Keep `TestDynamicToolSchemas`.
- `tests/test_dummy_provider.py` (new, small): `_strip_reminder` restores the
  exact user content, so `"plan"` and `"plan mode"` still select their canned
  flows when the reminder is appended.
- `tests/test_web_ws.py`: existing flows should pass; add one assertion that
  no `<system-reminder>` text appears in replayed transcripts.

New `tests/test_tool_availability.py`:
- declarations: exactly the three session tools are restricted; every other
  tool is `ALL_MODES`;
- prompt drift: `builder._EXECUTE_ONLY_TOOLS` / `_PLAN_ONLY_TOOLS` equal the
  catalog declarations;
- policy matrix for every tool × both modes, including the one-entry cap,
  the open-todos rule, and their ordering (the cap is checked first);
- executor refuses an unavailable call without invoking the checkpoint;
- cache invariant: one enter/approval cycle through `SessionManager` yields
  exactly one distinct serialized tool list and one distinct system prompt.

Docs: update `docs/plans/tool-driven-plan-mode.md` sections that describe
prompt rebuilds and phase-tool swaps; fix the stale
`docs/bugs/known-bugs.md:159-163` note.

## 6. Edge cases

- **Same-batch transition:** `enter_plan_mode` followed by `todo_write` in one
  assistant message — per-call availability is evaluated live; the second is
  refused with a PLAN-mode correction. After an approved proposal, a later
  `todo_write` is allowed and `propose_plan` is refused; `enter_plan_mode` is
  refused by the one-entry cap even if no todo list exists yet.
- **One-entry cap:** a successful entry — or a turn that starts in PLAN —
  spends the turn's cycle. `enter_plan_mode` stays refused for the rest of the
  turn even if todos are finished or cleared; the next turn resets it.
- **Both guards:** the counter is checked before the todo rule, so the model
  is not told to clear todos when the cycle is already spent.
- **Re-proposal after denial:** a denied/feedback `propose_plan` leaves the
  turn in PLAN; `propose_plan` stays available for a corrected proposal.
  Only `enter_plan_mode` is capped.
- **Token accounting:** request-only reminders are not in the local window
  estimate (they are added after `request_messages()`/compaction) but are in
  API `usage`. The local ratio undercounts by the reminder size; the 80%/95%
  thresholds absorb it.
- **Open todos within a turn:** unfinished items written earlier in the same
  turn block planning until they are finished or cleared; the refusal text
  says so. This applies only before the turn's first entry.
- **Approval mid-run:** `_finish_proposal` transitions before the next request;
  the next reminder is recomputed from live state.
- **Sticky PLAN across turns:** the first request carries the PLAN reminder
  on a request-local copy of the user message.
- **Execute turn with live todos:** the turn starts with an empty list, so
  its first request carries no todo reminder; one written by `todo_write`
  rides the request after that call. The stored messages are unchanged.
- **Turn-scoped todos:** a new turn clears the previous list and emits one
  empty `TodoUpdate`; the warning above the input dock is mode-independent.
  Slash commands do not clear; all-completed lists do not warn but are
  cleared at the next turn start.
- **Reload of an old stored prompt:** `_prompt_stale` forces one rebuild on
  the next `prepare_turn`; the old SQLite row is never sent again.
- **Compaction:** folds the message body and keeps the leading system+tools
  prefix byte-identical; only the message suffix changes. Reminders are never
  in the buffer, so compaction cannot preserve or summarize them.
- **Cancellation repair:** unaffected; reminders are request-only.
- **Tool ordering:** fixed by catalog import order; do not sort or filter.
- **Dummy provider:** strip the reminder from user content before its exact
  equality dispatch; tool-result matching already uses `startswith`.

## 7. Verification

```bash
cd /Users/jiaxiao/PycharmProjects/playground/agents/coding

.venv/bin/python -m pytest -q \
  tests/test_context_mode.py tests/test_plan_mode.py tests/test_registry.py \
  tests/test_tool_availability.py tests/test_tools_todo.py \
  tests/test_tools_enter_plan_mode.py tests/test_tools_propose_plan.py \
  tests/test_tools_question.py tests/test_file_scope.py \
  tests/test_agent_loop.py tests/test_compact_command.py \
  tests/test_provider_reasoning.py tests/test_renderer.py \
  tests/test_web_api.py tests/test_web_events.py tests/test_web_ws.py

.venv/bin/python -m pytest -q

# A plan flow pauses for approval, which needs a real terminal (the CLI's
# gate reads raw keys); run it interactively, or rely on the WS tests.
printf 'read\n/quit\n'      | TEST=cli .venv/bin/tod
```

Expected: the plan workflow still completes interactively (the dummy's
`plan` / `plan mode` beats still fire; a bare `plan` input in an EXECUTE
turn now gets the mode refusal instead of "Unknown tool"); tool rows/cards
render; no `<system-reminder>` text appears in CLI output, replay, or
SQLite; `todo_write` stays hidden; and after the first request of a
conversation, a live DeepSeek run shows stable `prompt_cache_hit_tokens`
across iterations — after the optional usage parsing below, or by
inspecting the raw API response/log.

Also check the warning path: with unfinished todos, the generic warning shows
above the CLI prompt / web input dock in any mode; sending a message clears
the todo panel; slash commands, `/mode` included, do not clear. The web
banner re-appears after a reconnect while the condition holds.

```bash
# Web UI harness (optional): with unfinished todos, the banner shows above
# the input in any mode; send a message; the panel clears.
```

## 8. Suggestions / follow-ups

- The static prompt and static tool list are the main win; retaining the
  full prompt across compaction removes the third prefix change. Reminders
  are cheap because they sit after the last cached prefix and their own
  tokens are the only loss. Request-only keeps stale state out of history.
- Observability: parse `usage.prompt_cache_hit_tokens` /
  `prompt_cache_miss_tokens` into `TokenUsage` and log them per request —
  currently toddler ignores them, so the cache benefit is invisible. This is
  a prerequisite for the live verification above.
- Deployment changes the system prompt and tools block once; existing
  conversations take one full cache miss on their first post-deploy request.
  That is the expected cost of the new prefix, not a regression.
- Prior-work titles remain the only intentional system-prompt change
  (conversation start). The full prompt is kept after compaction rather than
  swapping in a compact variant, which costs a few tokens but preserves the
  prefix; moving prior titles tail-side would be a later optimization.
- If conversation resumption becomes important, persist the todo list (and
  optionally plan mode) as conversation metadata, not messages; see the
  persistence note in section 4.

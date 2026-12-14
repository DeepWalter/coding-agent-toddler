"""SessionManager — owns the lifecycle of a session.

Wires together the Agent, Context, Tools, and Storage layers so the CLI
layer only needs to talk to ONE object instead of directly importing from
six packages.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

from toddler.agent.events import (
    AgentCancelled,
    AgentEvent,
    AgentFinished,
    ConversationTitle,
    ToolCallEnd,
)
from toddler.agent.loop import AgentLoop
from toddler.agent.state import AgentState
from toddler.checkpoint import create_checkpoint_callback
from toddler.checkpoint.manager import CheckpointManager
from toddler.checkpoint.models import (
    AgentStateSnapshot,
    Checkpoint,
    RollbackResult,
)
from toddler.config.models import TurnConfig, resolve_slot
from toddler.config.settings import Settings
from toddler.context.manager import (
    CANCELLED_TOOL_RESULT,
    CompactionResult,
    ContextManager,
)
from toddler.llm import BaseLLMProvider, Message, TokenUsage
from toddler.session.lock import SessionLock, SessionLockManager
from toddler.session.models import MAX_TITLE_LENGTH, Conversation, Session
from toddler.session.state_machine import SessionStateMachine
from toddler.session.storage import StorageManager
from toddler.tools import create_default_registry
from toddler.tools.base import AgentMode, ToolResult
from toddler.tools.builtin.todo import TodoItem, has_unfinished_todos
from toddler.tools.manager import ToolManager
from toddler.tools.policy import FileScopePolicy, PermissionMode

logger = logging.getLogger(__name__)

#: Shown above the input dock while the todo list still has unfinished
#: items — the next message starts a turn, and every turn starts empty.
TODO_RESET_WARNING = (
    "Unfinished todos will be cleared when your next message starts a turn."
)

# ======================================================================
# SessionManager
# ======================================================================


class SessionManager:
    """Owns the lifecycle of a session — wires Agent, Context, and Storage.

    The CLI talks ONLY to this object.  It creates and manages:

    - ToolManager (registry, availability, executor)
    - ContextManager (+ its internal sub-components)
    - AgentLoop (lazily)
    - CheckpointManager (deferred until session resolution)

    Parameters
    ----------
    settings:
        Resolved settings from env vars + CLI args.
    storage_manager:
        Manager for persistent sessions.
    llm:
        LLM provider shared with the agent loop and auto-titling.
    repo_root:
        Absolute path to the working directory.
    """

    def __init__(
        self,
        settings: Settings,
        storage_manager: StorageManager,
        llm: BaseLLMProvider,
        *,
        repo_root: Path | None = None,
    ) -> None:
        self._settings = settings
        self._storage_mgr = storage_manager
        self._llm = llm
        self._repo_root = repo_root or Path.cwd()

        # Build checkpointing (session-scoped, set_session called later)
        self._ckpt_mgr = CheckpointManager(
            storage_mgr=storage_manager,
            repo_root=self._repo_root,
        )

        # Session lifecycle — IDLE / RUNNING / FINISHED.  The agent owns
        # the plan/execute mode, gating, and todos.
        self._sm = SessionStateMachine()

        # The gating mode a freshly built agent starts with.  The agent
        # owns the live value; this seed survives conversation switches,
        # which drop the agent but must not silently reset gating.
        self._permission_seed = PermissionMode.MANUAL

        # Where the tools' files live — the working directory the tool
        # manager's permission manager places every call against, rather
        # than judging paths from wherever the process happens to be.
        self._scope_policy = FileScopePolicy(
            workspace_root=self._repo_root,
            restricted=settings.restricted_paths,
        )

        # Build the tool system.  Every tool is always registered — the
        # serialized list is part of the provider's cached prefix and must
        # never change mid-conversation.
        self._tool_manager = ToolManager(
            create_default_registry(),
            checkpoint_cb=create_checkpoint_callback(
                ckpt_manager=self._ckpt_mgr,
            ),
            scope_policy=self._scope_policy,
        )

        # Current session + context (set via resolve())
        self._session: Session | None = None
        self._conv: Conversation | None = None
        self._ctx: ContextManager | None = None
        self._agent_impl: AgentLoop | None = None

        # The model + effort this conversation runs with, resolved from its
        # row — or from the settings' slot when the row names none.  A turn
        # pins a copy of it; the selection itself is what the *next* turn
        # reads, which is why the switch methods replace it rather than
        # mutate it.
        self._selection: TurnConfig | None = None

        # Persistence tracking (manager owns this, not the context).
        self._base_seq: int = 0

        # One live process per session — the claim file under
        # ``<session_dir>/sessions`` is held for as long as this manager
        # owns the session and removed in :meth:`close`.
        self._locks = SessionLockManager(settings.session_dir / "sessions")
        self._lock: SessionLock | None = None

    # ==================================================================
    # Session lifecycle
    # ==================================================================

    async def resolve(
        self,
        session_id: str | None = None,
        *,
        new_session: bool = False,
    ) -> Session:
        """Resolve or create a session and activate its conversation context.

        Must be called once before :meth:`process_turn`.  After this returns,
        :attr:`session` and :attr:`context` are ready for use.

        Parameters
        ----------
        session_id:
            When set, resume the session with this ID.  Raises
            :class:`~toddler.session.lock.SessionInUseError` when another
            process already holds it.
        new_session:
            Start a fresh session even when the project has one to resume.
            Without a *session_id* and without this flag, the most
            recently used session started in the working directory is
            resumed when it is free; a project with no history — or whose
            last session another process holds — gets a new one.
        """
        # Re-resolving starts over; drop any claim from a previous call.
        self._release_lock()
        self._session, self._lock = self._pick_session(
            session_id, new_session=new_session,
        )

        self._ctx = ContextManager(
            self._llm,
            config=self._settings_config(),
            project_root=self._repo_root,
            memory_dir=self._settings.session_dir,
        )
        self._conv = self._storage_mgr.get_or_create_active_conversation(
            self._session.id,
        )
        await self._activate_context()

        if self._ckpt_mgr is not None:
            self._ckpt_mgr.set_session(self._session.id)
        logger.info(f"Session resolved: {self._session.id[:12]}...")
        return self._session

    def _pick_session(
        self, session_id: str | None, *, new_session: bool,
    ) -> tuple[Session, SessionLock]:
        """Choose the session to run and claim it.

        An explicit ID is claimed as asked — a busy one raises rather than
        quietly opening something else.  Auto-resume is a preference, not
        an instruction: the project's last used session is taken when it
        is free, and a fresh session is opened when another process
        already has it.
        """
        if session_id:
            session = self._storage_mgr.get_or_create(
                session_id, cwd=str(self._repo_root),
            )
            return session, self._locks.acquire(session.id)

        if not new_session:
            last = self._storage_mgr.last_for_project(self._repo_root)
            if last is not None:
                lock = self._locks.try_acquire(last.id)
                if lock is not None:
                    logger.info(
                        f"Resuming session {last.id[:12]} for "
                        f"{self._repo_root}."
                    )
                    return last, lock
                logger.info(
                    f"Session {last.id[:12]} is open in another process — "
                    f"starting a new one."
                )

        session = self._storage_mgr.create(cwd=str(self._repo_root))
        return session, self._locks.acquire(session.id)

    def _release_lock(self) -> None:
        """Drop this manager's claim on its session, if it has one."""
        lock, self._lock = self._lock, None
        if lock is not None:
            lock.release()

    async def close(self) -> None:
        """Release the session and prune it if nothing ever happened in it.

        Every exit path calls this — REPL, one-shot, and the web lifespan
        — so the claim file is deleted rather than left for the next
        process's sweep.  Pruning happens before the release, so the
        delete cannot race a process that has just claimed the session.
        """
        try:
            if self._lock is not None:
                await self.prune_if_empty()
        finally:
            self._release_lock()

    @property
    def session(self) -> Session | None:
        """The current session, or *None* if :meth:`resolve` hasn't been called."""  # noqa: E501
        return self._session

    @property
    def context(self) -> ContextManager | None:
        """The current conversation context, or *None* before :meth:`resolve`."""  # noqa: E501
        return self._ctx

    @property
    def conversation(self) -> Conversation | None:
        """The current conversation model, or *None* before :meth:`resolve`."""
        return self._conv

    @property
    def state_machine(self) -> SessionStateMachine:
        """The session state machine (exposed for slash-command dispatch)."""
        return self._sm

    @property
    def permission_mode(self) -> PermissionMode:
        """The live gating mode (the agent's, or the seed before it exists)."""
        if self._agent_impl is not None:
            return self._agent_impl.permission_mode
        return self._permission_seed

    @property
    def agent_mode(self) -> AgentMode:
        """The agent's live mode; EXECUTE before the agent exists."""
        if self._agent_impl is not None:
            return self._agent_impl.mode
        return AgentMode.EXECUTE

    @property
    def scope_policy(self) -> FileScopePolicy:
        """Where this session's workspace and restricted paths are."""
        return self._scope_policy

    @property
    def todos(self) -> tuple[TodoItem, ...]:
        """The live todo list (empty before the agent exists)."""
        if self._agent_impl is not None:
            return self._agent_impl.todos
        return ()

    @property
    def mode_label(self) -> str:
        """User-facing mode label for the REPL header.

        Returns ``"PLAN"`` while the agent is in plan mode.  Otherwise
        returns the permission gating label — ``"MANUAL"`` or
        ``"AUTO"``.
        """
        if self.agent_mode is AgentMode.PLAN:
            return "PLAN"
        return self.permission_mode.value.upper()

    @property
    def context_usage_pct(self) -> int | None:
        """Current context usage as a whole-number percentage (0–100+).

        Returns *None* when the context hasn't been initialized yet
        (before :meth:`resolve`).
        """
        if self._ctx is None:
            return None
        return round(self._ctx.usage_ratio * 100)

    # ==================================================================
    # Model selection
    # ==================================================================

    @property
    def selection(self) -> TurnConfig:
        """The model + effort this conversation runs with."""
        return self._current_selection()

    @property
    def model(self) -> str:
        """The model spec this conversation runs with, for display."""
        return self._current_selection().spec

    @property
    def effort(self) -> str | None:
        """The thinking-effort tier this conversation runs with."""
        return self._current_selection().reasoning_effort

    @property
    def model_slot(self) -> str:
        """The slot this conversation's model was selected by, for display.

        The row's own slot wins; a row that names none (fresh, or written
        before the column existed) reports the slot the settings select —
        which is what :meth:`_activate_context` resolves its model from in
        that case, so the answer is the truth rather than a guess.

        Provenance, not identity, and callers must treat it as a claim to
        check rather than a fact: a slot retargeted since the conversation
        was created names a model this conversation does not run, so a
        reader showing "which row is selected" has to confirm the slot
        still resolves to :attr:`model` first.
        """
        if self._conv is not None and self._conv.model_slot:
            return self._conv.model_slot
        return self._settings.model

    @property
    def model_slots(self) -> dict[str, str]:
        """The named model slots, as the settings value them."""
        return self._settings.model_slots

    def set_model(self, slot: str) -> TurnConfig:
        """Select the model slot this conversation runs with.

        Write-through: the row is stamped and the token accounting re-keyed
        at once, so the next turn reads the new model from memory and a
        reload reads it from disk.  The slot *name* is stamped alongside the
        spec it resolves to — provenance for a picker, never identity: two
        slots can name the same model, and which row the user pointed at is
        not recoverable from the spec.

        Raises :class:`ValueError` when *slot* names no configured slot.
        """
        # The stored name is canonical (lowercase), so a surface comparing a
        # picker row against it cannot miss on casing alone.
        name = slot.strip().lower()
        return self._apply_selection(
            replace(
                self._current_selection(),
                spec=resolve_slot(name, self._settings.model_slots),
            ),
            slot=name,
        )

    def set_effort(self, effort: str | None) -> TurnConfig:
        """Select the thinking-effort tier this conversation runs with.

        *None* leaves the endpoint's own default in place.
        """
        return self._apply_selection(
            replace(self._current_selection(), reasoning_effort=effort),
        )

    def _settings_config(self) -> TurnConfig:
        """Build the turn config the settings slots describe.

        What a conversation starts on.  Only the settings know a slot's
        value, so the spec is resolved here rather than stored as one.
        """
        return TurnConfig(
            spec=self._settings.model_spec,
            reasoning_effort=self._settings.reasoning_effort,
        )

    def _current_selection(self) -> TurnConfig:
        """The live selection, falling back to the settings' slot."""
        if self._selection is None:
            self._selection = self._settings_config()
        return self._selection

    def _apply_selection(
        self, config: TurnConfig, slot: str | None = None,
    ) -> TurnConfig:
        """Adopt *config*: re-key the context, stamp the row, persist it.

        The token count is zeroed when the model changes — it was computed
        by the old encoding, and ``model`` is the key it is valid for.

        *slot* names the model slot the selection came from, stamped on the
        conversation as provenance (see
        :meth:`set_model`).  Only a model switch passes one: an effort
        switch leaves the stored slot alone, since it says nothing about
        which model the conversation runs.
        """
        rekeyed = config.spec != self._current_selection().spec
        self._selection = config
        if self._ctx is not None:
            self._ctx.set_config(config)
        if self._conv is not None:
            self._conv.model = config.spec
            self._conv.reasoning_effort = config.reasoning_effort
            if slot is not None:
                self._conv.model_slot = slot
            if rekeyed:
                self._conv.total_tokens = 0
            self._storage_mgr.update_conversation(self._conv)
        return config

    # ==================================================================
    # Turn execution
    # ==================================================================

    async def process_turn(  # noqa: C901
        self,
        user_input: str,
        *,
        force_plan: bool = False,
    ) -> AsyncIterator[AgentEvent]:
        """Run one complete agent turn — user input through to finish.

        The turn runs against the agent's long-lived state.  ``--plan``
        flags the turn for plan mode; otherwise the agent resumes in the
        mode it holds — an unapproved plan survives the turn, so the next
        message keeps planning.  The loop itself resets only the
        turn-scoped values (the todo list and the plan-entry count) at
        the start of each run.

        Yields :class:`AgentEvent` objects for the CLI to render.  The loop
        always ends with a terminal event (:class:`AgentFinished`,
        :class:`AgentCancelled`, or a fatal error) — the CLI stops the
        streaming renderer on those, so ending otherwise would strand the
        terminal in the alternate screen.
        """
        # --- Resolve the turn's model and effort ---
        # Read once, here, and threaded down as a parameter: every request
        # this turn makes carries this same pair, so a selection change
        # mid-turn cannot split one turn across two models.
        config = self._current_selection()

        # --- Conversation-start checkpoint (first turn only) ---
        self._create_conversation_start_checkpoint()

        # --- Auto-title new conversations ---
        # The truncated first input is the visible fallback; the first LLM
        # request of the conversation also asks the endpoint for a proper
        # title (DeepSeek's title feature).  *title_baseline* remembers the
        # seed so a generated title only replaces it while the user has not
        # renamed the conversation.
        request_title = False
        title_baseline: str | None = None
        if self._conv is not None and not self._conv.title:
            self._conv.title = user_input[:MAX_TITLE_LENGTH]
            title_baseline = self._conv.title
            request_title = True

        # --- Begin the turn's lifecycle ---
        # ``--plan`` flags the turn for plan mode *before* the lifecycle
        # transition, so the first state broadcast already reads PLAN —
        # no flash of the old label.  Otherwise the agent's own mode
        # resumes: an open plan stays open.
        if force_plan:
            self.enter_plan()
        self._sm.begin_turn()

        # --- Collect prior conversation summaries ---
        prior_titles = self._get_prior_titles()
        if self._ctx is not None:
            self._ctx.set_cross_conversation_context(prior_titles)

        try:
            async for event in self._run_phase(
                user_input,
                config=config,
                request_title=request_title,
            ):
                if isinstance(event, ConversationTitle):
                    self._apply_generated_title(
                        event.title, title_baseline,
                    )
                    continue
                yield event
        finally:
            self._sm.mark_finished()

    async def cancel_turn(self) -> list[ToolCallEnd]:
        """Record a cancelled turn, repair state, and persist it.

        The agent state survives the cancellation — a plan cancelled
        mid-approval stays open, so the next message resumes planning
        instead of dropping to execution.  It repairs the in-memory
        context: the partial messages stay so the next turn can continue
        from them, a dangling assistant ``tool_use`` is answered with a
        cancelled ``tool_result``, and a cancellation marker is appended
        so the model knows the previous turn was cut short.  The repair
        is persisted immediately via :meth:`save` — the cancelled turn
        survives a restart instead of waiting for the next turn's
        ``save()``.  Observers are notified so the web UI picks up the
        surviving mode and its own busy state.

        Returns one :class:`ToolCallEnd` per dangling call the repair
        answered — the same cancelled result the saved transcript
        replays.  A live front-end broadcasts them so its cards settle
        like a reloaded transcript's instead of showing no output.
        """
        repaired = (
            self._ctx.mark_turn_cancelled()
            if self._ctx is not None
            else []
        )
        await self.save()
        self._sm.notify_observers()
        return [
            ToolCallEnd(
                tool_id=block.tool_id or "",
                tool_name=block.tool_name or "",
                input=block.tool_input or {},
                result=ToolResult(
                    tool_id=block.tool_id or "",
                    tool_name=block.tool_name or "",
                    success=False,
                    output="",
                    error=CANCELLED_TOOL_RESULT,
                ),
            )
            for block in repaired
        ]

    def enter_plan(self) -> None:
        """Flag the next turn for plan mode (``/plan``, ``--plan``)."""
        self.agent.enter_plan()

    def set_mode(
        self,
        mode: AgentMode,
        *,
        permission_mode: PermissionMode | None = None,
    ) -> None:
        """Apply a manual mode intervention to the agent.

        *permission_mode* rides in the same update, so leaving an open
        plan and flipping gating is one change — and the web UI hears
        about it once.
        """
        if permission_mode is not None:
            self._permission_seed = permission_mode
        self.agent.set_mode(mode, permission_mode=permission_mode)

    def set_permission_mode(self, mode: PermissionMode) -> None:
        """Set the permission gating mode.

        The seed carries the value across conversation switches.  A live
        agent is updated in place — its state observer notifies the UI;
        before the agent exists there is nothing else to tell, so the
        state-machine observers are notified directly.
        """
        self._permission_seed = mode
        if self._agent_impl is not None:
            self._agent_impl.set_permission_mode(mode)
        else:
            self._sm.notify_observers()

    def _on_agent_state_changed(self, state: AgentState) -> None:
        """Mirror the agent's gating into the seed and refresh the UI.

        A gating flip feeds the UI's session payload
        (``permission_mode``) but is not a lifecycle transition, so the
        state-machine observers — the web's ``session_info`` broadcaster
        — must be told explicitly.
        """
        self._permission_seed = state.permission_mode
        self._sm.notify_observers()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _create_conversation_start_checkpoint(self) -> None:
        """Create a checkpoint at the start of a new conversation."""
        if (
            self._ckpt_mgr is not None
            and self._conv is not None
            and self._conv.message_count == 0
        ):
            try:
                self._ckpt_mgr.create(
                    description=(
                        "Start of conversation "
                        f"{self._conv.sequence_num}"
                    ),
                    tool_name="conversation_start",
                    agent_state=AgentStateSnapshot(
                        mode="execute", iteration=0,
                    ),
                    message_index=-1,
                )
            except Exception:
                logger.exception(
                    "Failed to create conversation-start checkpoint."
                )

    def _apply_generated_title(
        self, title: str, baseline: str | None,
    ) -> None:
        """Adopt an endpoint-written conversation title.

        *baseline* is the seed title captured when the first request was
        made.  ``None`` means this turn did not ask for a title, so one
        arriving anyway (a gateway volunteering it) is ignored.  The title
        is adopted only while the conversation still carries the seed — a
        user rename mid-turn wins.

        Persisted immediately, like :meth:`rename_conversation`, and
        observers are notified so the web UI's ``session_info`` frame picks
        it up.  A cosmetic write must not kill the turn, hence the catch.
        """
        if self._conv is None or baseline is None:
            return
        title = title.strip()[:MAX_TITLE_LENGTH]
        if not title or title == baseline or self._conv.title != baseline:
            return
        self._conv.title = title
        try:
            self._storage_mgr.update_conversation(self._conv)
            self._sm.notify_observers()
        except Exception:
            logger.exception(
                "Failed to persist the generated conversation title."
            )

    async def _activate_context(self) -> None:
        """Load messages from storage and populate the context buffer.

        The manager
        reads messages from the DB, builds the initial list (including any
        synthetic compaction summary), and hands it to
        :meth:`ContextManager.load`.
        """
        if self._conv is None or self._ctx is None:
            return

        # The conversation's own selection wins; a row that names none (fresh,
        # or written before the column existed) falls back to the slot the
        # settings select.
        self._selection = (
            TurnConfig(
                spec=self._conv.model,
                reasoning_effort=self._conv.reasoning_effort,
            )
            if self._conv.model
            else self._settings_config()
        )
        self._ctx.set_config(self._selection)

        after_seq = self._conv.compacted_at_seq or -1
        recent = self._storage_mgr.get_messages(
            session_id=self._conv.session_id,
            conversation_id=self._conv.id,
            after_sequence=after_seq,
        )

        self._base_seq = after_seq + 1
        initial: list[Message] = []

        if self._conv.compacted_summary:
            initial.append(
                Message.user(
                    "[Compacted history — summary of the conversation"
                    " so far]\n\n"
                    + self._conv.compacted_summary
                )
            )

        initial.extend(recent)
        self._ctx.load(initial)

        # Seed the token-count baseline from the persisted conversation row so
        # the first count_tokens() call skips a full tiktoken re-estimate.
        # Only valid when the stored count is nonzero AND was computed with
        # the model the window is now keyed to — the row can have been
        # written by another process (the REPL and ``tod serve`` share one
        # database), so the check is not tautological.
        if (
            self._conv.total_tokens > 0
            and self._conv.model is not None
            and self._conv.model == self._ctx.model
        ):
            self._ctx.set_token_baseline(
                total_tokens=self._conv.total_tokens,
                message_count=len(initial),
            )

    def _get_prior_titles(self) -> list[str] | None:
        """Collect titles of prior conversations in the same session."""
        if self._storage_mgr is None or self._conv is None:
            return None
        summaries = self._storage_mgr.get_conversation_summaries(
            self._conv.session_id,
            exclude_id=self._conv.id,
        )
        if not summaries:
            return None
        return [title for _, title in summaries]

    async def _run_phase(
        self, user_input: str, *, config: TurnConfig,
        request_title: bool = False,
    ) -> AsyncIterator[AgentEvent]:
        """Run one agent-loop phase and persist afterward.

        Extracts token usage from the terminal event — :class:`AgentFinished`
        or :class:`AgentCancelled` — and accumulates it into the session
        totals.
        """
        stream = self._settings.streaming_enabled
        gen = self.agent.run(
            user_input,
            config=config,
            max_iterations=self._settings.max_iterations,
            stream=stream,
            request_title=request_title,
        )

        usage: TokenUsage | None = None

        async for event in gen:
            if isinstance(event, (AgentFinished, AgentCancelled)):
                usage = event.usage
            yield event

        # Persist after the phase completes.
        await self._maybe_persist_phase(usage)

    async def _maybe_persist_phase(
        self,
        event_or_usage: AgentFinished | AgentCancelled | TokenUsage | None,
    ) -> None:
        """Persist token usage and context after a phase completes.

        Accepts a terminal event (:class:`AgentFinished` or
        :class:`AgentCancelled`) or a plain :class:`TokenUsage` — the
        path :meth:`_run_phase` uses.
        """
        usage: TokenUsage | None
        if isinstance(event_or_usage, (AgentFinished, AgentCancelled)):
            usage = event_or_usage.usage
        else:
            usage = event_or_usage

        if self._ctx is not None:
            if usage is not None and self._storage_mgr is not None:
                self._storage_mgr.accumulate_tokens(
                    self._session.id, usage,
                )
            await self.save()

    # ------------------------------------------------------------------
    # The turn-reset warning
    # ------------------------------------------------------------------

    @property
    def todo_reset_warning(self) -> bool:
        """Whether unfinished todos are waiting for the next turn to clear.

        Mode-independent: any message that starts a turn clears the list,
        so the warning is the list's own unfinished state.  It is
        state-derived, not a one-shot event, so it survives reconnects.
        """
        return has_unfinished_todos(self.todos)

    # ==================================================================
    # Conversation management
    # ==================================================================

    async def new_conversation(self, title: str | None = None) -> None:
        """Start a new conversation, archiving the current one.

        If *title* is provided and the current conversation is non-empty,
        it is set on the current conversation before archiving.

        When the current conversation has no messages it is simply reused
        (title updated in-place) rather than archived — archiving an empty
        conversation would only create junk.
        """
        if self._ctx is None:
            return

        # The agent state belongs to the conversation: a new one starts
        # in EXECUTE with no todos.  Dropping the loop is what resets it;
        # the gating seed rides along.
        self._agent_impl = None

        if title and self._conv:
            self._conv.title = title.strip() or None
        await self.save()

        conv = self._conv
        if conv is not None and conv.message_count == 0:
            # Current conversation is empty — just rename it in-place
            # instead of archiving and creating a new one.
            if title:
                self._storage_mgr.update_conversation(conv)
            return

        if conv is not None:
            self._storage_mgr.archive_conversation(conv.id)

        # Always create a fresh conversation — never reuse a stale "active"
        # conversation that may have been left behind by a bug or crash.
        # The selection rides along: /clear starts a new conversation, not a
        # new model.  So does the slot it was picked by, or /clear would
        # reset the picker to reporting the settings' slot.
        selection = self._current_selection()
        # Read the outgoing conversation's slot before the assignment below
        # replaces it — the property reads the *current* row.
        slot = self.model_slot
        self._conv = self._storage_mgr.create_conversation(
            self._session.id,
            model=selection.spec,
            reasoning_effort=selection.reasoning_effort,
            model_slot=slot,
        )
        await self._activate_context()

    def rename_conversation(self, title: str) -> bool:
        """Retitle the active conversation in place.

        Unlike :meth:`new_conversation` this archives nothing: a title is
        metadata, so the conversation keeps its transcript, its sequence
        number and its place as the active one — the auto-title simply
        never fires again, since it only fills an empty title.

        The title is stripped and clamped to :data:`MAX_TITLE_LENGTH`, the
        same rule the auto-title applies to a first user input.  Returns
        ``False`` when no conversation is active, or when *title* carries
        nothing but whitespace.
        """
        if self._conv is None:
            return False
        title = title.strip()[:MAX_TITLE_LENGTH]
        if not title:
            return False
        self._conv.title = title
        self._storage_mgr.update_conversation(self._conv)
        return True

    async def resume_conversation(self, conversation_id: str) -> None:
        """Switch to an existing (usually archived) conversation.

        Archives the current conversation before switching so only one
        conversation is active at a time.

        Raises :class:`ValueError` if the conversation is not found.
        """
        if self._ctx is None:
            return

        # Archive the current conversation so only one is active at a time.
        prev_conv = self._conv
        if prev_conv is not None:
            self._storage_mgr.archive_conversation(
                prev_conv.id,
            )

        try:
            # Resolve by sequence number (#N) or UUID.
            if conversation_id.isdigit():
                conv = self._storage_mgr.get_conversation_by_sequence(
                    self._session.id, int(conversation_id),
                )
                if conv is None:
                    raise ValueError(
                        f"Conversation #{conversation_id} not found."
                    )
            else:
                conv = self._storage_mgr.get_conversation(conversation_id)
                if conv is None:
                    raise ValueError(
                        f"Conversation '{conversation_id[:16]}...' not found."
                    )
        except ValueError:
            # A bad id must be a no-op — undo the archiving so the
            # current conversation stays active and visible.
            if prev_conv is not None:
                prev_conv.status = "active"
                self._storage_mgr.update_conversation(prev_conv)
            raise

        # Reactivate the resumed conversation.  The agent state belonged
        # to the conversation we are leaving; the next access builds a
        # fresh one in EXECUTE with the gating seed.
        conv.status = "active"
        self._conv = conv
        self._agent_impl = None
        await self._activate_context()

    async def switch_session(self, session_id: str) -> None:
        """Switch to a different session by ID.

        Raises :class:`ValueError` if the session is not found, and
        :class:`~toddler.session.lock.SessionInUseError` if another
        process holds it — the manager stays on the session it was on.
        """
        session = self._storage_mgr.get(session_id)
        if session is None:
            raise ValueError(
                f"Session '{session_id[:16]}...' not found."
            )

        if self._session is not None and session.id == self._session.id:
            return  # Already here — and re-claiming our own file would fail.

        # Claim the target before disturbing the current one: a busy
        # session raises here, leaving the manager where it was.
        lock = self._locks.acquire(session.id)

        # Build the new context and swap it in only once it has loaded; a
        # failure leaves — and keeps claiming — the session we came from.
        previous_state = (
            self._session, self._ctx, self._conv,
            self._selection, self._base_seq,
        )
        try:
            self._session = session
            self._ctx = ContextManager(
                self._llm,
                config=self._settings_config(),
                project_root=self._repo_root,
                memory_dir=self._settings.session_dir,
            )
            self._conv = self._storage_mgr.get_or_create_active_conversation(
                session.id,
            )
            await self._activate_context()
        except Exception:
            (
                self._session, self._ctx, self._conv,
                self._selection, self._base_seq,
            ) = previous_state
            # This process is not switching after all — do not keep
            # another process out of the session it does not use.
            lock.release()
            raise

        # Reset the agent so it captures the new context — it holds the
        # one it was built with — and the state that belonged to the
        # session we are leaving.
        self._agent_impl = None

        if self._ckpt_mgr is not None:
            self._ckpt_mgr.set_session(self._session.id)

        # The switch succeeded: let go of the session we came from.
        previous, self._lock = self._lock, lock
        if previous is not None:
            previous.release()

    # ==================================================================
    # Persistence
    # ==================================================================

    async def compact_context(self) -> CompactionResult | None:
        """Manually compact the active conversation context and persist it.

        Backs the ``/compact`` slash command.  Runs the compaction
        routine regardless of the auto-compaction token threshold; on
        success the metadata (``compacted_summary`` /
        ``compacted_at_seq``) is persisted immediately via
        :meth:`save`, so a reload shows the summarised transcript
        without waiting for the next turn.  Returns *None* when there
        was nothing to summarise or the summarisation failed — the
        context is then unchanged and nothing is written.
        """
        if self._ctx is None or self._conv is None:
            return None
        logger.warning(
            f"Manual compaction requested — compacting "
            f"{len(self._ctx.messages)} messages..."
        )
        result = await self._ctx.compact()
        if result is not None:
            await self.save()
        return result

    async def save(self) -> None:
        """Persist new messages and conversation metadata to the database.

        Reads new messages from the context (those added since the last
        :meth:`ContextManager.acknowledge`), persists them to the messages
        table, and updates the conversation row.  Also persists compaction
        metadata if a compaction occurred during the last turn.
        """
        if self._ctx is None or self._conv is None:
            return

        # Persist new messages.
        new_msgs = self._ctx.new_messages
        for msg in new_msgs:
            self._storage_mgr.append_message(
                self._conv.session_id,
                msg,
                conversation_id=self._conv.id,
            )
        self._ctx.acknowledge()
        self._conv.message_count += len(new_msgs)

        # Persist compaction metadata if a compaction occurred.
        cmeta = self._ctx.last_compaction
        if cmeta is not None:
            self._conv.compacted_summary = cmeta.summary
            # Compute compacted_at_seq.
            body_before = cmeta.messages_before - 1  # minus system msg
            body_after = cmeta.messages_after - 1     # minus system msg
            summarized = max(0, body_before - body_after)
            if summarized > 0:
                prev = self._conv.compacted_at_seq or self._base_seq - 1
                self._conv.compacted_at_seq = prev + summarized
            self._ctx.clear_compaction_result()

        # Snapshot the current context size so a future reload can seed the
        # baseline and skip a full tiktoken re-estimate.  The count is only
        # comparable across loads when the model is unchanged, so persist the
        # selection that produced it — the *spec*, not the slot, so that
        # retargeting a slot cannot re-point this row at a model that never
        # ran it.
        self._conv.total_tokens = self._ctx.count_tokens()
        self._conv.model = self._ctx.model
        self._conv.reasoning_effort = self._current_selection().reasoning_effort  # noqa: E501

        # Persist conversation metadata.
        self._storage_mgr.update_conversation(self._conv)

    async def prune_if_empty(self) -> None:
        """Delete the current session if no messages were added.

        Called on REPL exit to avoid leaving ghost sessions.
        """
        if self._session is None:
            return

        session = self._storage_mgr.get(self._session.id)
        if session is not None and session.message_count == 0:
            self._storage_mgr.delete(self._session.id)

    # ==================================================================
    # Accessors
    # ==================================================================

    @property
    def agent(self) -> AgentLoop:
        """Lazily build and return the agent loop.

        ``self._ctx`` is a stable reference — once created it never changes
        (activate() swaps the conversation inside it, not the instance
        itself), so the loop captures it in ``__init__``.  The loop also
        owns the agent state for the conversation's lifetime; the session
        subscribes so a gating change can reach the UI.
        """
        if self._agent_impl is None:
            self._agent_impl = AgentLoop(
                llm_provider=self._llm,
                tool_manager=self._tool_manager,
                settings=self._settings,
                context=self._ctx,
            )
            # Seed the conversation's gating before subscribing: this is
            # not a live state change, so it owes the UI no frame.
            self._agent_impl.set_permission_mode(self._permission_seed)
            self._agent_impl.add_observer(self._on_agent_state_changed)
        return self._agent_impl

    @property
    def storage_manager(self) -> StorageManager:
        """The storage manager (for listing sessions, etc.)."""
        return self._storage_mgr

    # ==================================================================
    # Checkpoint delegation
    # ==================================================================

    @property
    def checkpoint_manager(self) -> CheckpointManager | None:
        """The checkpoint manager, or *None* if checkpoints are disabled."""
        return self._ckpt_mgr

    def rollback_to(self, checkpoint_id: str) -> RollbackResult:
        """Rollback to a checkpoint — delegates to :class:`CheckpointManager`.

        Raises :class:`ValueError` if checkpoints are disabled.
        """
        if self._ckpt_mgr is None:
            raise ValueError("Checkpoints are not available.")
        return self._ckpt_mgr.rollback_to(checkpoint_id)

    def list_checkpoints(self) -> list[Checkpoint]:
        """List checkpoints for the current session.

        Raises :class:`ValueError` if checkpoints are disabled.
        """
        if self._ckpt_mgr is None:
            raise ValueError("Checkpoints are not available.")
        return self._ckpt_mgr.list_for_session()

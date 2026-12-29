"""Tests for plan mode — state machine, tool gating, the tool-driven plan
loop, and the CLI's approval handler.
"""

from __future__ import annotations

import pytest

from tests.mocks import text_response, tool_use_response
from toddler.agent.events import (
    AgentCancelled,
    AgentFinished,
    AgentPaused,
    TodoUpdate,
    ToolCallEnd,
)
from toddler.cli.renderer import ConfirmResult
from toddler.llm import LLMResponse, Message, MessageBlock, TokenUsage
from toddler.llm.base import BaseLLMProvider
from toddler.session.state_machine import (
    SessionMode,
    SessionStateMachine,
)
from toddler.tools.base import AgentMode
from toddler.tools.builtin.plan import Plan
from toddler.tools.builtin.todo import TodoItem, TodoStatus
from toddler.tools.policy import (
    ActionType,
    Decision,
    FileScope,
    Permission,
    PermissionMode,
    RiskLevel,
)
from toddler.tools.prompts import PromptAnswer

# ============================================================================
# Helper — build a Plan with a generated id
# ============================================================================


# ============================================================================
# SessionStateMachine lifecycle tests
# ============================================================================


class TestSessionStateMachineTransitions:

    @pytest.fixture
    def sm(self) -> SessionStateMachine:
        return SessionStateMachine()

    def test_initial_mode_is_idle(self, sm):
        assert sm.current_mode == SessionMode.IDLE

    def test_a_turn_runs(self, sm):
        assert sm.begin_turn() == SessionMode.RUNNING
        assert sm.current_mode == SessionMode.RUNNING

    def test_mark_finished_ends_the_turn(self, sm):
        sm.begin_turn()
        sm.mark_finished()
        assert sm.current_mode == SessionMode.FINISHED

    def test_mark_finished_is_a_noop_without_a_running_turn(self, sm):
        sm.mark_finished()
        assert sm.current_mode == SessionMode.IDLE

    def test_begin_turn_normalizes_a_finished_turn(self, sm):
        sm.begin_turn()
        sm.mark_finished()
        assert sm.begin_turn() == SessionMode.RUNNING

    def test_begin_turn_normalizes_an_interrupted_turn(self, sm):
        """A turn cut off while RUNNING starts fresh on the next one."""
        sm.begin_turn()
        assert sm.begin_turn() == SessionMode.RUNNING
        assert sm.current_mode == SessionMode.RUNNING

    def test_reset_goes_to_idle(self, sm):
        sm.begin_turn()
        sm.reset()
        assert sm.current_mode == SessionMode.IDLE

    def test_invalid_transition_returns_false(self, sm):
        assert sm.transition(SessionMode.FINISHED) is False
        assert sm.current_mode == SessionMode.IDLE

    def test_observer_notified_after_each_transition(self, sm):
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        sm.begin_turn()
        assert seen == [SessionMode.RUNNING]
        sm.mark_finished()
        assert seen == [SessionMode.RUNNING, SessionMode.FINISHED]

    def test_observer_not_notified_on_invalid_transition(self, sm):
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        assert sm.transition(SessionMode.FINISHED) is False
        assert seen == []

    def test_notify_observers_manual_call(self, sm):
        """Observers see a change even when state changed without a
        transition (e.g. permission-gating flips)."""
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        sm.notify_observers()
        assert seen == [SessionMode.IDLE]


# ============================================================================
# Tool-driven plan workflow
# ============================================================================


class MockPlanLLMProvider(BaseLLMProvider):
    """Scripted responses for the tool-driven plan flow.

    The sequence is consumed one response per LLM call; when it is
    exhausted a plain end-turn follows.  Every call records the tool list
    and system prompt it was offered, so a test can assert the prefix is
    byte-stable across the mode changes.
    """

    def __init__(self, sequence: list[LLMResponse] | None = None):
        self._sequence = sequence or []
        self._seq_index = 0
        self.call_count = 0
        self.messages_history: list[list[Message]] = []
        self.system_prompts: list[str] = []
        self.call_configs: list[tuple[str, str | None]] = []
        self.title_requests: list[bool] = []
        self.tools_history: list[list[dict]] = []

    async def generate(
        self, messages, tools, *, model, reasoning_effort=None,
        max_completion_tokens=4096, response_format=None, temperature=0.0,
        stream=True, request_title=False,
    ):
        self.messages_history.append(messages)
        self.system_prompts.append(
            messages[0].content
            if messages and messages[0].role == "system"
            else ""
        )
        self.call_configs.append((model, reasoning_effort))
        self.title_requests.append(request_title)
        self.tools_history.append(tools)
        self.call_count += 1
        if self._seq_index < len(self._sequence):
            response = self._sequence[self._seq_index]
            self._seq_index += 1
            return response
        return LLMResponse(
            messages=[Message.assistant([
                MessageBlock.content_block("Research complete."),
            ])],
            stop_reason="end_turn",
            usage=TokenUsage(input_tokens=20, output_tokens=10),
        )

    async def generate_compact(self, prompt, *, model):
        return "compacted"


def _mock_plan(*, title: str = "Mock Plan") -> Plan:
    return Plan(
        title=title,
        markdown="## Mock Plan\n\n1. Do the thing.",
    )


def _proposal(
    plan: Plan | None = None, *, tool_id: str = "plan-1",
) -> LLMResponse:
    plan = plan or _mock_plan()
    return tool_use_response(
        "propose_plan",
        {"title": plan.title, "plan_markdown": plan.markdown},
        tool_id=tool_id,
    )


def _enter_plan(*, tool_id: str = "enter-1") -> LLMResponse:
    return tool_use_response("enter_plan_mode", {}, tool_id=tool_id)


def _tool_names(request_tools: list[dict]) -> list[str]:
    """The tool names of one request, in registry order."""
    return [t["function"]["name"] for t in request_tools]


def _request_text(message: Message) -> str:
    """The text a request's last message actually carries on the wire.

    A user message's reminder is a second content block, which the
    provider concatenates after the user's own text; a tool message's
    reminder is appended to its last tool_result.
    """
    return message.content + "".join(
        b.tool_result_content or ""
        for b in message.blocks
        if b.type == "tool_result"
    )


class TestSessionManagerPlanWorkflow:
    """The plan loop inside one AgentLoop run."""

    @pytest.fixture
    def settings(self, tmp_path):
        from toddler.config.settings import Settings
        return Settings(session_dir=tmp_path, streaming_enabled=False)

    @pytest.fixture
    def storage_mgr(self, tmp_path):
        from toddler.session.database import SQLiteDatabase
        from toddler.session.storage import StorageManager

        db = SQLiteDatabase(tmp_path / "test_plan.db")
        db.open()
        return StorageManager(db)

    @pytest.fixture
    def llm(self):
        return MockPlanLLMProvider()

    @pytest.fixture
    async def session_mgr(self, settings, storage_mgr, llm):
        from toddler.session.manager import SessionManager

        mgr = SessionManager(
            settings=settings,
            storage_manager=storage_mgr,
            llm=llm,
        )
        await mgr.resolve()
        return mgr

    async def _collect(self, gen) -> list:
        events = []
        async for event in gen:
            events.append(event)
        return events

    async def _until_paused(self, gen):
        """Collect events through the propose_plan approval pause."""
        events = []
        async for event in gen:
            events.append(event)
            if isinstance(event, AgentPaused):
                return events, event
        return events, None

    async def _answer(self, session_mgr, paused, choice: int, text=None):
        """Answer the plan's gate with *choice* (0 approve, 1 approve and
        run automatic, 2 deny, 3 feedback)."""
        return session_mgr.agent.answer_tool_call(
            paused.tool_id,
            [PromptAnswer(choice=choice, content=text)],
        )

    @pytest.mark.asyncio
    async def test_simple_execution_path(self, session_mgr):
        events = await self._collect(session_mgr.process_turn("fix a typo"))
        assert not any(isinstance(e, AgentPaused) for e in events)
        assert len([e for e in events if isinstance(e, AgentFinished)]) == 1
        # A plain turn that ends normally settles the machine.
        assert session_mgr.state_machine.current_mode == SessionMode.FINISHED

    @pytest.mark.asyncio
    async def test_plan_mode_pauses_on_an_ordinary_gate(self, session_mgr, llm):
        llm._sequence = [_proposal()]
        _, paused = await self._until_paused(
            session_mgr.process_turn("refactor the database layer", force_plan=True),
        )
        assert paused is not None
        assert paused.tool_id == "plan-1"
        assert paused.prompt.title == "Approve this plan?"
        assert paused.prompt.content == "## Mock Plan\n\n1. Do the thing."
        assert paused.prompt.content_format == "markdown"
        assert paused.prompt.description == "Mock Plan"
        assert len(paused.prompt.choices.data) == 4
        # The proposal is a tool call in the same run — no tool-less
        # proposal request follows it.  Every tool is registered even in
        # PLAN: the serialized list is part of the cached prefix.
        first_tools = _tool_names(llm.tools_history[0])
        assert len(first_tools) == 15
        assert "propose_plan" in first_tools
        assert "todo_write" in first_tools
        # The first request of the plan turn carries the reminder on a
        # request-local copy of the user message.
        first_request = llm.messages_history[0][-1]
        assert first_request.role == "user"
        assert "Current mode: PLAN" in _request_text(first_request)
        # The stored message is clean — the closing tag only ever appears
        # in a request-only reminder (the system prompt's prose mentions
        # the opening tag but never closes it).
        assert all(
            "</system-reminder>" not in _request_text(msg)
            for msg in session_mgr.context.messages
        )

    @pytest.mark.asyncio
    async def test_approve_executes_in_the_same_run(self, session_mgr, llm):
        llm._sequence = [_proposal(), text_response("Executing plan.")]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert await self._answer(session_mgr, paused, 0) is True

        remaining = await self._collect(gen)
        assert llm.call_count == 2
        assert len([e for e in remaining if isinstance(e, AgentFinished)]) == 1
        # The approved turn hands EXECUTE to the next message, and the
        # session lifecycle settles in FINISHED.
        assert session_mgr.agent_mode is AgentMode.EXECUTE
        assert (
            session_mgr.state_machine.current_mode
            is SessionMode.FINISHED
        )

        # The approved call resolves and runs: its tool result is the
        # approval ack, not the executor's unknown-tool error.
        ends = [
            e for e in remaining
            if isinstance(e, ToolCallEnd) and e.tool_name == "propose_plan"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None
        assert ends[0].result.success
        assert "approved" in ends[0].result.output

        # The tools and prompt are byte-identical across the mode change.
        # No todos are live, so the EXECUTE request carries no reminder.
        assert llm.tools_history[0] == llm.tools_history[1]
        assert llm.system_prompts[0] == llm.system_prompts[1]
        second_request = llm.messages_history[1][-1]
        assert "<system-reminder>" not in _request_text(second_request)

    @pytest.mark.asyncio
    async def test_approve_and_run_automatic_switches_gating(
        self, tmp_path,
    ):
        """The auto approval flips the session to AUTO, so the write
        behind the plan does not pause."""
        from toddler.config.settings import Settings
        from toddler.session.database import SQLiteDatabase
        from toddler.session.manager import SessionManager
        from toddler.session.storage import StorageManager

        db = SQLiteDatabase(tmp_path / "auto.db")
        db.open()
        llm = MockPlanLLMProvider([
            _proposal(),
            tool_use_response(
                "write_file",
                {
                    "file_path": str(tmp_path / "out.txt"),
                    "content": "done",
                },
                tool_id="write-1",
            ),
            text_response("Done."),
        ])
        mgr = SessionManager(
            settings=Settings(
                session_dir=tmp_path, streaming_enabled=False,
            ),
            storage_manager=StorageManager(db),
            llm=llm,
            repo_root=tmp_path,
        )
        await mgr.resolve()

        gen = mgr.process_turn("write a file", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert paused is not None
        # Row 1 is "Approve and run automatic".
        assert await self._answer(mgr, paused, 1) is True
        events = await self._collect(gen)

        assert mgr.permission_mode is PermissionMode.AUTO
        assert not [e for e in events if isinstance(e, AgentPaused)]
        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd) and e.tool_name == "write_file"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None and ends[0].result.success
        assert (tmp_path / "out.txt").read_text() == "done"

    @pytest.mark.asyncio
    async def test_the_title_rides_only_the_first_request(
        self, session_mgr, llm,
    ):
        first = _proposal()
        first.title = "Plan the refactor"
        llm._sequence = [first, text_response("Executing plan.")]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)
        assert llm.title_requests == [True, False]

    @pytest.mark.asyncio
    async def test_double_approve_is_stale(self, session_mgr, llm):
        llm._sequence = [_proposal(), text_response("Executing plan.")]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 0) is True
        assert await self._answer(session_mgr, paused, 0) is False
        await self._collect(gen)
        assert llm.call_count == 2

    @pytest.mark.asyncio
    async def test_deny_after_approve_is_ignored(self, session_mgr, llm):
        llm._sequence = [_proposal(), text_response("Executing plan.")]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 0) is True
        assert await self._answer(session_mgr, paused, 2) is False
        remaining = await self._collect(gen)
        assert len([e for e in remaining if isinstance(e, AgentFinished)]) == 1

    @pytest.mark.asyncio
    async def test_deny_outright_ends_the_turn(self, session_mgr, llm):
        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 2) is True
        remaining = await self._collect(gen)
        finished = [e for e in remaining if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert finished[0].stopped is True
        assert finished[0].reason == "Plan rejected by user."
        # The rejected plan stays open for the next message.
        assert session_mgr.agent_mode is AgentMode.PLAN

    @pytest.mark.asyncio
    async def test_denied_plan_resumes_on_the_next_turn(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            _proposal(tool_id="plan-1"),
            _proposal(_mock_plan(title="Revised"), tool_id="plan-2"),
            text_response("Executing plan."),
        ]
        gen = session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        )
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 2) is True
        await self._collect(gen)

        # No force_plan: the open plan resumes and re-proposes.
        gen = session_mgr.process_turn("continue")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert paused.tool_id == "plan-2"
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)

    @pytest.mark.asyncio
    async def test_plan_turn_ending_without_a_decision_stays_plan(
        self, session_mgr, llm,
    ):
        """A model that ends its plan turn in prose (no proposal) leaves
        the plan open — the next message is still a plan turn."""
        llm._sequence = [text_response("What should I change first?")]
        await self._collect(session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        ))
        assert session_mgr.agent_mode is AgentMode.PLAN

    @pytest.mark.asyncio
    async def test_new_conversation_leaves_an_open_plan(
        self, session_mgr, llm,
    ):
        """Plan mode is conversation-scoped: a new conversation starts
        without the plan (or an armed /plan flag) the old one carried."""
        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        )
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 2) is True
        await self._collect(gen)
        assert session_mgr.agent_mode is AgentMode.PLAN

        await session_mgr.new_conversation()
        assert session_mgr.agent_mode is AgentMode.EXECUTE
        assert session_mgr.agent_mode is AgentMode.EXECUTE

    @pytest.mark.asyncio
    async def test_new_conversation_clears_a_pending_plan(self, session_mgr):
        session_mgr.enter_plan()
        await session_mgr.new_conversation()
        assert session_mgr.agent_mode is AgentMode.EXECUTE

    @pytest.mark.asyncio
    async def test_resume_conversation_leaves_an_open_plan(
        self, session_mgr, llm,
    ):
        """The plan belonged to the conversation we switch away from."""
        await self._collect(session_mgr.process_turn("fix a typo"))
        first = session_mgr.conversation.id
        await session_mgr.new_conversation()

        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        )
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 2) is True
        await self._collect(gen)
        assert session_mgr.agent_mode is AgentMode.PLAN

        await session_mgr.resume_conversation(first)
        assert session_mgr.agent_mode is AgentMode.EXECUTE

    @pytest.mark.asyncio
    async def test_feedback_reproposes(self, session_mgr, llm):
        llm._sequence = [
            _proposal(_mock_plan(), tool_id="plan-1"),
            _proposal(_mock_plan(title="Revised Plan"), tool_id="plan-2"),
            text_response("Done."),
        ]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(
            session_mgr, paused, 3, "avoid sqlite",
        ) is True

        revised = None
        async for event in gen:
            if isinstance(event, AgentPaused):
                revised = event
                break
        assert revised is not None
        assert revised.tool_id == "plan-2"
        assert revised.prompt.description == "Revised Plan"
        assert llm.call_count == 2
        tool_results = [
            block.tool_result_content or ""
            for msg in session_mgr.context.messages
            if msg.role == "tool"
            for block in msg.blocks
            if block.type == "tool_result"
        ]
        assert any("avoid sqlite" in text for text in tool_results)

        assert await self._answer(session_mgr, revised, 0) is True
        remaining = await self._collect(gen)
        assert len([e for e in remaining if isinstance(e, AgentFinished)]) == 1

    @pytest.mark.asyncio
    async def test_approve_after_feedback_is_stale(self, session_mgr, llm):
        llm._sequence = [
            _proposal(tool_id="plan-1"),
            _proposal(tool_id="plan-2"),
        ]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(
            session_mgr, paused, 3, "try again",
        ) is True
        assert await self._answer(session_mgr, paused, 0) is False

        second = None
        async for event in gen:
            if isinstance(event, AgentPaused):
                second = event
                break
        assert second is not None
        assert second.tool_id == "plan-2"

    @pytest.mark.asyncio
    async def test_invalid_plan_returns_a_tool_error(self, session_mgr, llm):
        llm._sequence = [
            tool_use_response(
                "propose_plan",
                {"title": "", "plan_markdown": ""},
                tool_id="bad-plan",
            ),
            text_response("Done."),
        ]
        events = await self._collect(
            session_mgr.process_turn("refactor the database layer", force_plan=True),
        )
        assert not any(isinstance(e, AgentPaused) for e in events)
        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd) and e.tool_name == "propose_plan"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None
        assert not ends[0].result.success
        assert "Invalid propose_plan call" in (ends[0].result.error or "")

    @pytest.mark.asyncio
    async def test_cancel_at_the_plan_pause(self, session_mgr, llm):
        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert session_mgr.agent.answer_tool_call(
            paused.tool_id, None,
        ) is True
        remaining = await self._collect(gen)
        assert any(isinstance(e, AgentCancelled) for e in remaining)
        # Cancelling the pause keeps the plan open; the turn itself is
        # over.
        assert session_mgr.agent_mode is AgentMode.PLAN
        assert (
            session_mgr.state_machine.current_mode
            is SessionMode.FINISHED
        )

    @pytest.mark.asyncio
    async def test_todo_updates_during_execution(self, session_mgr, llm):
        llm._sequence = [
            _proposal(),
            tool_use_response(
                "todo_write",
                {"todos": [
                    {"content": "Do the thing", "status": "in_progress"},
                ]},
                tool_id="todo-1",
            ),
            text_response("Done."),
        ]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 0) is True

        events = await self._collect(gen)
        updates = [e for e in events if isinstance(e, TodoUpdate)]
        assert len(updates) == 1
        assert updates[0].items[0].content == "Do the thing"

    @pytest.mark.asyncio
    async def test_plan_entry_pins_manual_gating(self, session_mgr, llm):
        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        await self._until_paused(gen)
        assert session_mgr.permission_mode is PermissionMode.MANUAL

    @pytest.mark.asyncio
    async def test_simple_execution_keeps_auto(self, session_mgr):
        session_mgr.set_permission_mode(PermissionMode.AUTO)
        events = await self._collect(session_mgr.process_turn("fix a typo"))
        assert session_mgr.permission_mode is PermissionMode.AUTO
        assert not any(isinstance(e, AgentPaused) for e in events)

    @pytest.mark.asyncio
    async def test_a_pending_plan_resets_permission_to_manual(
        self, session_mgr, llm,
    ):
        llm._sequence = [_proposal()]
        session_mgr.set_permission_mode(PermissionMode.AUTO)
        # Seed PLAN without the entry's gating pin, so the turn-start rule
        # is what the assertion exercises.
        session_mgr.agent.set_mode(AgentMode.PLAN)
        gen = session_mgr.process_turn("make this better")
        await self._until_paused(gen)
        assert session_mgr.permission_mode is PermissionMode.MANUAL

    # ------------------------------------------------------------------
    # Model-initiated entry
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_enter_plan_mode_swaps_the_turn_into_research(
        self, session_mgr, llm,
    ):
        llm._sequence = [_enter_plan(), _proposal()]
        events, paused = await self._until_paused(
            session_mgr.process_turn("add a small helper"),
        )
        assert paused is not None

        # The tool list never changes — availability is evaluated per call.
        assert llm.tools_history[0] == llm.tools_history[1]
        assert len(_tool_names(llm.tools_history[0])) == 15
        # One system prompt documents both modes and survives the switch.
        assert llm.system_prompts[0] == llm.system_prompts[1]
        assert "### EXECUTE" in llm.system_prompts[0]
        assert "### PLAN (Research)" in llm.system_prompts[0]

        # The second request's tail reminder announces the new mode; the
        # first request in EXECUTE carries no mode reminder.
        first_request = llm.messages_history[0][-1]
        assert "<system-reminder>" not in _request_text(first_request)
        second_request = llm.messages_history[1][-1]
        assert second_request.role == "tool"
        assert "Current mode: PLAN" in _request_text(second_request)

        assert session_mgr.mode_label == "PLAN"
        assert session_mgr.permission_mode is PermissionMode.MANUAL

        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd)
            and e.tool_name == "enter_plan_mode"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None and ends[0].result.success

    @pytest.mark.asyncio
    async def test_approval_keeps_the_prefix_stable(
        self, session_mgr, llm,
    ):
        """Enter and approval leave the tools and system prompt byte-equal."""
        llm._sequence = [
            _enter_plan(), _proposal(), text_response("Executing plan."),
        ]
        gen = session_mgr.process_turn("add a small helper")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)

        assert llm.tools_history[0] == llm.tools_history[1]
        assert llm.tools_history[1] == llm.tools_history[2]
        assert len(set(llm.system_prompts[:3])) == 1
        # No todos are live, so the post-approval request is reminder-free.
        third_request = llm.messages_history[2][-1]
        assert "</system-reminder>" not in _request_text(third_request)

    @pytest.mark.asyncio
    async def test_the_plan_entry_cap_resets_on_the_next_turn(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            _enter_plan(), _proposal(), text_response("Executing plan."),
            _enter_plan(tool_id="enter-2"),
            _proposal(tool_id="plan-2"),
        ]
        gen = session_mgr.process_turn("add a small helper")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)

        # The next turn may enter plan mode again — one cycle per turn.
        gen = session_mgr.process_turn("do more")
        events, paused = await self._until_paused(gen)
        assert paused is not None and paused.tool_id == "plan-2"
        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd)
            and e.tool_name == "enter_plan_mode"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None and ends[0].result.success

    @pytest.mark.asyncio
    async def test_a_forced_plan_turn_still_registers_every_tool(
        self, session_mgr, llm,
    ):
        llm._sequence = [_proposal(), text_response("Executing plan.")]
        gen = session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        )
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert len(_tool_names(llm.tools_history[0])) == 15
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)

    @pytest.mark.asyncio
    async def test_entry_pins_manual_and_keeps_it_after_approval(
        self, session_mgr, llm,
    ):
        session_mgr.set_permission_mode(PermissionMode.AUTO)
        llm._sequence = [
            _enter_plan(), _proposal(), text_response("Executing plan."),
        ]
        gen = session_mgr.process_turn("add a small helper")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert session_mgr.permission_mode is PermissionMode.MANUAL
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)
        assert session_mgr.permission_mode is PermissionMode.MANUAL

    @pytest.mark.asyncio
    async def test_open_todos_block_model_initiated_entry_until_cleared(
        self, session_mgr, llm,
    ):
        """Unfinished work refuses the switch; clearing the list in the
        same message lets the next call in it enter."""
        llm._sequence = [
            LLMResponse(
                messages=[Message.assistant([
                    MessageBlock.tool_use_block(
                        "todo-1", "todo_write",
                        {"todos": [{"content": "Keep me", "status": "pending"}]},
                    ),
                    MessageBlock.tool_use_block(
                        "enter-1", "enter_plan_mode", {},
                    ),
                ])],
                stop_reason="tool_use",
                usage=TokenUsage(input_tokens=10, output_tokens=5),
            ),
            LLMResponse(
                messages=[Message.assistant([
                    MessageBlock.tool_use_block(
                        "todo-2", "todo_write", {"todos": []},
                    ),
                    MessageBlock.tool_use_block(
                        "enter-2", "enter_plan_mode", {},
                    ),
                ])],
                stop_reason="tool_use",
                usage=TokenUsage(input_tokens=10, output_tokens=5),
            ),
            _proposal(),
        ]
        gen = session_mgr.process_turn("add a small helper")
        events, paused = await self._until_paused(gen)
        assert paused is not None

        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd)
            and e.tool_name == "enter_plan_mode"
        ]
        # First refused (open todos), second accepted after the clear.
        assert len(ends) == 2
        assert ends[0].result is not None
        assert not ends[0].result.success
        assert "unfinished items" in (ends[0].result.error or "")
        assert ends[1].result is not None
        assert ends[1].result.success
        assert session_mgr.agent_mode is AgentMode.PLAN

    @pytest.mark.asyncio
    async def test_a_later_call_in_the_same_message_fails_cleanly(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            LLMResponse(
                messages=[Message.assistant([
                    MessageBlock.tool_use_block(
                        "enter-1", "enter_plan_mode", {},
                    ),
                    MessageBlock.tool_use_block(
                        "todo-1", "todo_write",
                        {"todos": [
                            {"content": "x", "status": "pending"},
                        ]},
                    ),
                ])],
                stop_reason="tool_use",
                usage=TokenUsage(input_tokens=10, output_tokens=5),
            ),
            _proposal(),
        ]
        gen = session_mgr.process_turn("add a small helper")
        events, paused = await self._until_paused(gen)
        assert paused is not None

        ends = {
            e.tool_name: e for e in events if isinstance(e, ToolCallEnd)
        }
        assert ends["enter_plan_mode"].result is not None
        assert ends["enter_plan_mode"].result.success
        assert ends["todo_write"].result is not None
        assert ends["todo_write"].result.success is False
        # Registered but unavailable now — not "Unknown tool" any more.
        assert "not available in PLAN mode" in (
            ends["todo_write"].result.error or ""
        )

        assert llm.tools_history[0] == llm.tools_history[1]


    # ------------------------------------------------------------------
    # Availability enforcement
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_propose_plan_in_execute_is_refused_without_a_pause(
        self, session_mgr, llm,
    ):
        llm._sequence = [_proposal(), text_response("Continuing.")]
        events = await self._collect(session_mgr.process_turn("fix a typo"))
        assert not any(isinstance(e, AgentPaused) for e in events)
        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd) and e.tool_name == "propose_plan"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None
        assert not ends[0].result.success
        assert "not available in EXECUTE mode" in (
            ends[0].result.error or ""
        )
        # The refusal is a failed result, not a stop: the model retries.
        assert llm.call_count == 2

    @pytest.mark.asyncio
    async def test_enter_plan_mode_in_plan_is_refused(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            text_response("Still researching."),
            _enter_plan(),
            _proposal(),
        ]
        await self._collect(session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        ))
        gen = session_mgr.process_turn("continue")
        events, paused = await self._until_paused(gen)
        assert paused is not None
        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd)
            and e.tool_name == "enter_plan_mode"
        ]
        assert len(ends) == 1
        assert ends[0].result is not None
        assert not ends[0].result.success
        assert "not available in PLAN mode" in (ends[0].result.error or "")

    @pytest.mark.asyncio
    async def test_enter_plan_mode_after_entry_is_refused(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            _enter_plan(),
            _enter_plan(tool_id="enter-2"),
            _proposal(),
        ]
        gen = session_mgr.process_turn("add a small helper")
        events, paused = await self._until_paused(gen)
        assert paused is not None
        ends = [
            e for e in events
            if isinstance(e, ToolCallEnd)
            and e.tool_name == "enter_plan_mode"
        ]
        assert len(ends) == 2
        assert ends[0].result is not None and ends[0].result.success
        assert ends[1].result is not None and not ends[1].result.success
        # Once the turn is in PLAN, the mode rule answers first.
        assert "not available in PLAN mode" in (ends[1].result.error or "")

    @pytest.mark.asyncio
    async def test_clearing_todos_does_not_restore_the_plan_cycle(
        self, session_mgr, llm,
    ):
        """A turn that starts in PLAN keeps its spent cycle even after the
        approved plan moves it to EXECUTE and the list is cleared."""
        llm._sequence = [
            _proposal(),
            LLMResponse(
                messages=[Message.assistant([
                    MessageBlock.tool_use_block(
                        "todo-1", "todo_write", {"todos": []},
                    ),
                    MessageBlock.tool_use_block(
                        "enter-2", "enter_plan_mode", {},
                    ),
                ])],
                stop_reason="tool_use",
                usage=TokenUsage(input_tokens=10, output_tokens=5),
            ),
            text_response("Done."),
        ]
        gen = session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        )
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 0) is True
        events = await self._collect(gen)

        ends = {
            e.tool_name: e for e in events if isinstance(e, ToolCallEnd)
        }
        assert ends["todo_write"].result is not None
        assert ends["todo_write"].result.success
        assert ends["enter_plan_mode"].result is not None
        assert not ends["enter_plan_mode"].result.success
        assert "already used its plan cycle" in (
            ends["enter_plan_mode"].result.error or ""
        )

    @pytest.mark.asyncio
    async def test_all_completed_todos_do_not_block_entry(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "done", "status": "completed"}]},
                tool_id="todo-1",
            ),
            _enter_plan(),
            _proposal(),
        ]
        gen = session_mgr.process_turn("add a small helper")
        events, paused = await self._until_paused(gen)
        assert paused is not None
        ends = {
            e.tool_name: e for e in events if isinstance(e, ToolCallEnd)
        }
        assert ends["todo_write"].result is not None
        assert ends["todo_write"].result.success
        assert ends["enter_plan_mode"].result is not None
        assert ends["enter_plan_mode"].result.success

    # ------------------------------------------------------------------
    # Request-only reminders
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_todo_reminder_rides_the_request_not_the_context(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "Do the thing", "status": "in_progress"}]},
                tool_id="todo-1",
            ),
            text_response("Working."),
        ]
        await self._collect(session_mgr.process_turn("do it"))

        second_request = llm.messages_history[1][-1]
        assert second_request.role == "tool"
        reminder = _request_text(second_request)
        assert "Current mode: EXECUTE. Todo list:" in reminder
        assert "- [>] Do the thing" in reminder

        # Nothing in the buffer or storage carries a reminder.  The
        # closing tag is the sentinel: the system prompt's prose names the
        # opening tag without ever closing one.
        for msg in session_mgr.context.messages:
            assert "</system-reminder>" not in _request_text(msg)
        stored = session_mgr.storage_manager.get_messages(
            session_id=session_mgr.session.id,
            conversation_id=session_mgr.conversation.id,
        )
        for msg in stored:
            assert "</system-reminder>" not in _request_text(msg)

    @pytest.mark.asyncio
    async def test_all_completed_todos_produce_no_reminder(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "done", "status": "completed"}]},
                tool_id="todo-1",
            ),
            text_response("Working."),
        ]
        await self._collect(session_mgr.process_turn("do it"))
        second_request = llm.messages_history[1][-1]
        assert "</system-reminder>" not in _request_text(second_request)

    # ------------------------------------------------------------------
    # Turn-scoped todos: reset, warning
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_a_new_turn_starts_with_no_todos(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "Keep me", "status": "pending"}]},
                tool_id="todo-1",
            ),
            text_response("Noted."),
            text_response("New task."),
        ]
        await self._collect(session_mgr.process_turn("track this"))
        assert [item.content for item in session_mgr.todos] == ["Keep me"]

        # The next turn — EXECUTE here — starts from an empty list.  The
        # previous turn's list was a display-only snapshot.
        events = await self._collect(session_mgr.process_turn("new task"))
        updates = [e for e in events if isinstance(e, TodoUpdate)]
        assert len(updates) == 1
        assert updates[0].items == ()
        assert session_mgr.todos == ()

        # The first request of the turn carries no todo reminder.
        first_request = llm.messages_history[2][-1]
        assert "</system-reminder>" not in _request_text(first_request)

    @pytest.mark.asyncio
    async def test_a_sticky_plan_turn_also_starts_empty(
        self, session_mgr, llm,
    ):
        session_mgr.agent.state.todos.replace(
            (TodoItem("Keep me", TodoStatus.PENDING),),
        )
        session_mgr.enter_plan()
        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn("continue")
        events, paused = await self._until_paused(gen)
        assert paused is not None
        updates = [e for e in events if isinstance(e, TodoUpdate)]
        assert len(updates) == 1 and updates[0].items == ()
        assert session_mgr.todos == ()

    @pytest.mark.asyncio
    async def test_todo_reset_warning_truth_table(self, session_mgr):
        # The warning is mode-independent: any next message starts a new
        # turn, and every turn starts with an empty list.
        assert session_mgr.todo_reset_warning is False

        session_mgr.enter_plan()
        assert session_mgr.todo_reset_warning is False

        todos = session_mgr.agent.state.todos
        todos.replace((TodoItem("a", TodoStatus.PENDING),))
        assert session_mgr.todo_reset_warning is True

        # Still true while a plan is armed and while one is open.
        session_mgr.enter_plan()
        assert session_mgr.todo_reset_warning is True

        todos.replace((TodoItem("a", TodoStatus.COMPLETED),))
        assert session_mgr.todo_reset_warning is False

        todos.replace((TodoItem("a", TodoStatus.IN_PROGRESS),))
        assert session_mgr.todo_reset_warning is True

    @pytest.mark.asyncio
    async def test_slash_commands_do_not_clear_todos(
        self, session_mgr, llm,
    ):
        from toddler.cli.commands import SlashCommandDispatcher

        llm._sequence = [
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "Keep me", "status": "pending"}]},
                tool_id="todo-1",
            ),
            text_response("Noted."),
        ]
        await self._collect(session_mgr.process_turn("track this"))
        assert [item.content for item in session_mgr.todos] == ["Keep me"]

        dispatcher = SlashCommandDispatcher(session_mgr=session_mgr)
        result = await dispatcher.dispatch("/mode auto")
        assert result.continue_repl
        assert [item.content for item in session_mgr.todos] == ["Keep me"]


class TestPermissionMode:
    """Permission gating via the stateless :class:`PermissionManager`."""

    # ------------------------------------------------------------------
    # Unit tests — PermissionManager
    # ------------------------------------------------------------------

    @pytest.mark.parametrize(
        ("mode", "perm", "scope", "expected"),
        [
            # Workspace files: the pairs each mode auto-approves.
            (
                PermissionMode.MANUAL,
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.MANUAL,
                Permission(ActionType.EXECUTE, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.MANUAL,
                Permission(ActionType.WRITE, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.MANUAL,
                Permission(ActionType.WRITE, RiskLevel.MUTATING),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (
                PermissionMode.MANUAL,
                Permission(ActionType.EXECUTE, RiskLevel.MUTATING),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (
                PermissionMode.MANUAL,
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.WRITE, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.WRITE, RiskLevel.MUTATING),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.MUTATING),
                FileScope.WORKSPACE,
                Decision.ALLOW,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.WRITE, RiskLevel.DANGEROUS),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            # A pair no mode lists asks rather than passing silently — a
            # new tool has to be given a pair the mode approves.
            (
                PermissionMode.AUTO,
                Permission(ActionType.READ, RiskLevel.MUTATING),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.READ, RiskLevel.DANGEROUS),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.INTERACT, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            # Outside the workspace nothing is automatic, AUTO included.
            (
                PermissionMode.MANUAL,
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.WRITE, RiskLevel.MUTATING),
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            (
                PermissionMode.MANUAL,
                Permission(ActionType.WRITE, RiskLevel.SAFE),
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.MUTATING),
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.SAFE),
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            # A restricted path is refused at every permission, in every
            # mode — no approval lifts it.
            (
                PermissionMode.MANUAL,
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.WRITE, RiskLevel.MUTATING),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.MUTATING),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.SAFE),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            # An inherent FORBIDDEN risk is refused outright in every mode
            # and scope — it is banned, not asked about.
            (
                PermissionMode.MANUAL,
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
                FileScope.WORKSPACE,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
                FileScope.WORKSPACE,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
                FileScope.EXTERNAL,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
        ],
    )
    def test_decide(self, mode, perm, scope, expected):
        from toddler.tools.policy import PermissionManager
        mgr = PermissionManager()
        assert mgr.decide(perm, scope, mode) is expected

    @pytest.mark.parametrize(
        ("perm", "scope", "expected"),
        [
            # Inside the workspace the inherent risk stands.
            (
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.WORKSPACE,
                Permission(ActionType.READ, RiskLevel.SAFE),
            ),
            (
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
                FileScope.WORKSPACE,
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
            ),
            # Outside the workspace the risk rises to DANGEROUS and the
            # action is kept — a read stays a read, only never automatic.
            (
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.EXTERNAL,
                Permission(ActionType.READ, RiskLevel.DANGEROUS),
            ),
            (
                Permission(ActionType.WRITE, RiskLevel.MUTATING),
                FileScope.EXTERNAL,
                Permission(ActionType.WRITE, RiskLevel.DANGEROUS),
            ),
            (
                Permission(ActionType.EXECUTE, RiskLevel.MUTATING),
                FileScope.EXTERNAL,
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
            ),
            # A restricted path rises to FORBIDDEN.
            (
                Permission(ActionType.READ, RiskLevel.SAFE),
                FileScope.RESTRICTED,
                Permission(ActionType.READ, RiskLevel.FORBIDDEN),
            ),
            (
                Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS),
                FileScope.RESTRICTED,
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
            ),
            # An inherent FORBIDDEN already stands at the top.
            (
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
                FileScope.RESTRICTED,
                Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN),
            ),
        ],
    )
    def test_elevate(self, perm, scope, expected):
        from toddler.tools.policy import PermissionManager
        assert PermissionManager().elevate(perm, scope) == expected

    def test_risk_is_ordered_from_safe_to_forbidden(self):
        assert RiskLevel.SAFE < RiskLevel.MUTATING < RiskLevel.DANGEROUS < RiskLevel.FORBIDDEN
        assert max(RiskLevel.SAFE, RiskLevel.DANGEROUS) is RiskLevel.DANGEROUS

    @pytest.mark.parametrize(
        ("perm", "expected"),
        [
            (Permission(ActionType.READ, RiskLevel.SAFE), False),
            (Permission(ActionType.READ, RiskLevel.DANGEROUS), False),
            (Permission(ActionType.WRITE, RiskLevel.SAFE), False),
            (Permission(ActionType.WRITE, RiskLevel.MUTATING), True),
            (Permission(ActionType.WRITE, RiskLevel.DANGEROUS), True),
            (Permission(ActionType.EXECUTE, RiskLevel.SAFE), False),
            (Permission(ActionType.EXECUTE, RiskLevel.MUTATING), True),
            (Permission(ActionType.EXECUTE, RiskLevel.DANGEROUS), True),
            (Permission(ActionType.EXECUTE, RiskLevel.FORBIDDEN), False),
            (Permission(ActionType.INTERACT, RiskLevel.SAFE), False),
        ],
    )
    def test_is_mutating(self, perm, expected):
        """Whether the executor checkpoints a call — read off the inherent
        permission the loop classified the call with, before any scope
        elevation."""
        assert perm.is_mutating is expected

    # Tests for plan-entry reset at the SessionManager level are in
    # TestSessionManagerPlanWorkflow above.


# ============================================================================
# CLIApp plan-approval handler
# ============================================================================


class _ScriptedRenderer:
    """No-op renderer whose confirm() returns scripted decisions.

    Only confirm() is awaited by the CLI handler; every other renderer
    call is recorded as a no-op so tests can assert dispatch order.
    """

    def __init__(self, decisions: list[ConfirmResult]) -> None:
        self._decisions = list(decisions)
        self.calls: list[str] = []

    async def confirm(
        self, prompt: str, choices: list[str], *,
        feedback_index: int | None = None,
        detail: str | None = None,  # noqa: ARG002
        input_label: str = "Feedback",  # noqa: ARG002
    ) -> ConfirmResult:
        self.calls.append("confirm")
        if self._decisions:
            return self._decisions.pop(0)
        return ConfirmResult(decision="deny")

    def __getattr__(self, name):
        def _record(*args, **kwargs):
            self.calls.append(name)

        return _record


class TestCLIAppPlanApproval:
    """Drive the CLI's generic gate handler end-to-end with a real
    session manager.

    The plan is approved like any other tool call — there is no
    plan-specific branch left — so these tests pin the shared path: the
    selected row's index is the answer, and the markdown body is shown
    before the prompt.
    """

    @pytest.fixture
    def settings(self, tmp_path):
        from toddler.config.settings import Settings
        return Settings(session_dir=tmp_path, streaming_enabled=False)

    @pytest.fixture
    def storage_mgr(self, tmp_path):
        from toddler.session.database import SQLiteDatabase
        from toddler.session.storage import StorageManager

        db_path = tmp_path / "test_plan.db"
        db = SQLiteDatabase(db_path)
        db.open()
        return StorageManager(db)

    @pytest.fixture
    def llm(self):
        return MockPlanLLMProvider()

    @pytest.fixture
    async def session_mgr(self, settings, storage_mgr, llm):
        from toddler.session.manager import SessionManager

        mgr = SessionManager(
            settings=settings,
            storage_manager=storage_mgr,
            llm=llm,
        )
        await mgr.resolve()
        return mgr

    @pytest.fixture
    def cli(self, settings, session_mgr):
        """CLIApp wired to the real session manager (renderer swapped later)."""
        from toddler.cli.app import CLIApp

        return CLIApp(settings=settings, session=session_mgr)

    async def _run_plan_turn(self, cli, *decisions) -> _ScriptedRenderer:
        """Run a plan-mode turn, answering the approval prompt with
        *decisions* in order."""
        renderer = _ScriptedRenderer(list(decisions))
        cli._renderer = renderer
        await cli._run_agent_turn(
            "refactor the database layer", force_plan=True,
        )
        return renderer

    @pytest.mark.asyncio
    async def test_approve_executes(self, cli, session_mgr, llm):
        """The approved row runs the tool and execution follows."""
        llm._sequence = [_proposal(), text_response("Executing plan.")]
        renderer = await self._run_plan_turn(
            cli, ConfirmResult(decision="approve", choice_index=0),
        )

        assert session_mgr.permission_mode == PermissionMode.MANUAL
        assert llm.call_count == 2
        assert renderer.calls.count("confirm") == 1
        # The turn's opening start() plus the post-approval reset.
        assert renderer.calls.count("start") == 2
        assert "on_pause_content" in renderer.calls
        assert "on_agent_finished" in renderer.calls

    @pytest.mark.asyncio
    async def test_deny_finishes_turn(self, cli, session_mgr, llm):
        """The deny row refuses the call and ends the turn."""
        llm._sequence = [_proposal()]
        renderer = await self._run_plan_turn(
            cli, ConfirmResult(decision="deny", choice_index=2),
        )

        assert llm.call_count == 1
        assert renderer.calls.count("confirm") == 1
        # The plan stays on screen: a denial resets nothing.
        assert renderer.calls.count("start") == 1
        assert "on_agent_finished" in renderer.calls

    @pytest.mark.asyncio
    async def test_feedback_reproposes_then_approves(
        self, cli, session_mgr, llm,
    ):
        """The feedback row re-proposes a plan, which is then approved —
        confirm() is asked twice."""
        llm._sequence = [
            _proposal(tool_id="plan-1"),
            _proposal(_mock_plan(title="Revised"), tool_id="plan-2"),
            text_response("Executing plan."),
        ]
        renderer = await self._run_plan_turn(
            cli,
            ConfirmResult(
                decision="feedback", feedback="avoid sqlite",
                choice_index=3,
            ),
            ConfirmResult(decision="approve", choice_index=0),
        )

        assert renderer.calls.count("confirm") == 2
        assert renderer.calls.count("on_pause_content") == 2
        # Opening start(), the feedback reset, and the approval reset.
        assert renderer.calls.count("start") == 3
        assert llm.call_count == 3
        assert "on_agent_finished" in renderer.calls

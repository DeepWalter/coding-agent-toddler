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
from toddler.agent.state_machine import (
    AgentMode,
    AgentStateMachine,
)
from toddler.cli.renderer import ConfirmResult
from toddler.llm import LLMResponse, Message, MessageBlock, TokenUsage
from toddler.llm.base import BaseLLMProvider
from toddler.tools.plan import Plan
from toddler.tools.policy import Decision, FileScope, Permission, PermissionMode
from toddler.tools.prompts import PromptAnswer

# ============================================================================
# Helper — build a Plan with a generated id
# ============================================================================


# ============================================================================
# AgentStateMachine transition tests
# ============================================================================


class TestAgentStateMachineTransitions:

    @pytest.fixture
    def sm(self) -> AgentStateMachine:
        return AgentStateMachine()

    def test_initial_mode_is_idle(self, sm):
        assert sm.current_mode == AgentMode.IDLE

    def test_a_turn_starts_executing(self, sm):
        assert sm.begin_turn() == AgentMode.EXECUTING

    def test_force_plan_starts_plan(self, sm):
        assert sm.begin_turn(force_plan=True) == AgentMode.PLAN

    def test_flag_plan_pending_forces_next_turn(self, sm):
        sm.flag_plan_pending()
        assert sm.begin_turn() == AgentMode.PLAN
        # Reset and begin again — flag is consumed, so normal EXECUTING.
        sm.reset()
        assert sm.begin_turn() == AgentMode.EXECUTING

    def test_plan_approves_to_executing(self, sm):
        sm.begin_turn(force_plan=True)
        assert sm.transition(AgentMode.EXECUTING) is True

    def test_plan_denies_to_finished(self, sm):
        sm.begin_turn(force_plan=True)
        assert sm.transition(AgentMode.FINISHED) is True

    def test_begin_turn_resumes_an_open_plan(self, sm):
        """A plan left open by the previous turn starts the next one."""
        sm.begin_turn(force_plan=True)
        assert sm.begin_turn() == AgentMode.PLAN
        assert sm.current_mode == AgentMode.PLAN

    def test_leave_plan_returns_the_next_turn_to_executing(self, sm):
        """The explicit exit (``/mode manual|auto``) ends an open plan."""
        sm.begin_turn(force_plan=True)
        assert sm.leave_plan() is True
        assert sm.current_mode == AgentMode.FINISHED
        assert sm.begin_turn() == AgentMode.EXECUTING

    def test_leave_plan_is_a_noop_without_a_plan(self, sm):
        sm.begin_turn()
        assert sm.leave_plan() is False
        assert sm.current_mode == AgentMode.EXECUTING

    def test_begin_turn_normalizes_an_interrupted_executing_turn(self, sm):
        """An interrupted EXECUTING turn keeps its mode; the next turn
        normalizes it and starts fresh."""
        sm.begin_turn()
        assert sm.begin_turn() == AgentMode.EXECUTING
        sm.flag_plan_pending()
        assert sm.begin_turn() == AgentMode.PLAN

    def test_mark_finished_from_executing(self, sm):
        sm.begin_turn()
        sm.mark_finished()
        assert sm.current_mode == AgentMode.FINISHED

    def test_executing_enters_plan_mid_turn(self, sm):
        sm.begin_turn()
        assert sm.current_mode == AgentMode.EXECUTING
        assert sm.transition(AgentMode.PLAN) is True
        assert sm.current_mode == AgentMode.PLAN

    def test_observer_notified_when_executing_enters_plan(self, sm):
        sm.begin_turn()
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        sm.transition(AgentMode.PLAN)
        assert seen == [AgentMode.PLAN]

    def test_reset_goes_to_idle(self, sm):
        sm.begin_turn(force_plan=True)
        sm.reset()
        assert sm.current_mode == AgentMode.IDLE

    def test_invalid_transition_returns_false(self, sm):
        assert sm.transition(AgentMode.FINISHED) is False
        assert sm.current_mode == AgentMode.IDLE

    def test_observer_notified_after_each_transition(self, sm):
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        sm.begin_turn(force_plan=True)
        assert seen == [AgentMode.PLAN]
        sm.transition(AgentMode.EXECUTING)
        assert seen == [AgentMode.PLAN, AgentMode.EXECUTING]

    def test_observer_not_notified_on_invalid_transition(self, sm):
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        assert sm.transition(AgentMode.FINISHED) is False
        assert seen == []

    def test_notify_observers_manual_call(self, sm):
        """Observers see a change even when state changed without a
        transition (e.g. permission-gating flips)."""
        seen = []
        sm.add_observer(lambda m: seen.append(m.current_mode))
        sm.notify_observers()
        assert seen == [AgentMode.IDLE]


# ============================================================================
# Tool-driven plan workflow
# ============================================================================


class MockPlanLLMProvider(BaseLLMProvider):
    """Scripted responses for the tool-driven plan flow.

    The sequence is consumed one response per LLM call; when it is
    exhausted a plain end-turn follows.  Every call records the tool list
    and system prompt it was offered, so the phase swaps can be asserted.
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
        """Answer the plan's gate with *choice* (0 approve, 1 deny,
        2 feedback)."""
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
        assert session_mgr.state_machine.current_mode == AgentMode.FINISHED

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
        assert len(paused.prompt.choices.data) == 3
        # The proposal is a tool call in the same run — no tool-less
        # proposal request follows it, and todo_write is not offered yet.
        first_tools = {t["function"]["name"] for t in llm.tools_history[0]}
        assert "propose_plan" in first_tools
        assert "todo_write" not in first_tools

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

        second_tools = {t["function"]["name"] for t in llm.tools_history[1]}
        assert "todo_write" in second_tools
        assert "propose_plan" not in second_tools
        assert "Current Mode: EXECUTE" in session_mgr.context.messages[0].content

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
        assert await self._answer(session_mgr, paused, 1) is False
        remaining = await self._collect(gen)
        assert len([e for e in remaining if isinstance(e, AgentFinished)]) == 1

    @pytest.mark.asyncio
    async def test_deny_outright_ends_the_turn(self, session_mgr, llm):
        llm._sequence = [_proposal()]
        gen = session_mgr.process_turn("refactor the database layer", force_plan=True)
        _, paused = await self._until_paused(gen)
        assert await self._answer(session_mgr, paused, 1) is True
        remaining = await self._collect(gen)
        finished = [e for e in remaining if isinstance(e, AgentFinished)]
        assert len(finished) == 1
        assert finished[0].stopped is True
        assert finished[0].reason == "Plan rejected by user."
        # The rejected plan stays open for the next message.
        assert session_mgr.state_machine.is_plan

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
        assert await self._answer(session_mgr, paused, 1) is True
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
        assert session_mgr.state_machine.is_plan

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
        assert await self._answer(session_mgr, paused, 1) is True
        await self._collect(gen)
        assert session_mgr.state_machine.is_plan

        await session_mgr.new_conversation()
        assert not session_mgr.state_machine.is_plan
        assert not session_mgr.state_machine.plan_pending

    @pytest.mark.asyncio
    async def test_new_conversation_clears_a_pending_plan(self, session_mgr):
        session_mgr.state_machine.flag_plan_pending()
        await session_mgr.new_conversation()
        assert not session_mgr.state_machine.plan_pending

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
        assert await self._answer(session_mgr, paused, 1) is True
        await self._collect(gen)
        assert session_mgr.state_machine.is_plan

        await session_mgr.resume_conversation(first)
        assert not session_mgr.state_machine.is_plan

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
            session_mgr, paused, 2, "avoid sqlite",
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
            session_mgr, paused, 2, "try again",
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
        # Cancelling the pause keeps the plan open.
        assert session_mgr.state_machine.is_plan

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
    async def test_plan_pending_flag_resets_permission_to_manual(
        self, session_mgr, llm,
    ):
        llm._sequence = [_proposal()]
        session_mgr.set_permission_mode(PermissionMode.AUTO)
        session_mgr.state_machine.flag_plan_pending()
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

        first_tools = {t["function"]["name"] for t in llm.tools_history[0]}
        assert "enter_plan_mode" in first_tools
        assert "todo_write" in first_tools
        assert "propose_plan" not in first_tools

        second_tools = {t["function"]["name"] for t in llm.tools_history[1]}
        assert "propose_plan" in second_tools
        assert "enter_plan_mode" not in second_tools
        assert "todo_write" not in second_tools

        assert "Current Mode: EXECUTE" in llm.system_prompts[0]
        assert "Current Mode: PLAN (Research)" in llm.system_prompts[1]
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
    async def test_approval_does_not_rearm_the_entry_tool(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            _enter_plan(), _proposal(), text_response("Executing plan."),
        ]
        gen = session_mgr.process_turn("add a small helper")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)

        third_tools = {t["function"]["name"] for t in llm.tools_history[2]}
        assert "todo_write" in third_tools
        assert "enter_plan_mode" not in third_tools
        assert "propose_plan" not in third_tools
        assert "Current Mode: EXECUTE" in llm.system_prompts[2]

    @pytest.mark.asyncio
    async def test_the_next_user_turn_rearms_the_entry_tool(
        self, session_mgr, llm,
    ):
        llm._sequence = [
            _enter_plan(), _proposal(), text_response("Executing plan."),
        ]
        gen = session_mgr.process_turn("add a small helper")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)

        await self._collect(session_mgr.process_turn("fix a typo"))
        next_tools = {t["function"]["name"] for t in llm.tools_history[3]}
        assert "enter_plan_mode" in next_tools
        assert "todo_write" in next_tools
        assert "propose_plan" not in next_tools

    @pytest.mark.asyncio
    async def test_a_forced_plan_turn_never_offers_the_entry_tool(
        self, session_mgr, llm,
    ):
        llm._sequence = [_proposal(), text_response("Executing plan.")]
        gen = session_mgr.process_turn(
            "refactor the database layer", force_plan=True,
        )
        _, paused = await self._until_paused(gen)
        assert paused is not None
        first_tools = {t["function"]["name"] for t in llm.tools_history[0]}
        assert "propose_plan" in first_tools
        assert "enter_plan_mode" not in first_tools
        assert "todo_write" not in first_tools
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
    async def test_todos_survive_the_switch(self, session_mgr, llm):
        llm._sequence = [
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "Keep me", "status": "pending"}]},
                tool_id="todo-1",
            ),
            _enter_plan(),
            _proposal(),
            text_response("Executing plan."),
        ]
        gen = session_mgr.process_turn("add a small helper")
        _, paused = await self._until_paused(gen)
        assert paused is not None
        assert [item.content for item in session_mgr.todos] == ["Keep me"]
        assert await self._answer(session_mgr, paused, 0) is True
        await self._collect(gen)
        assert [item.content for item in session_mgr.todos] == ["Keep me"]
        third_tools = {t["function"]["name"] for t in llm.tools_history[3]}
        assert "todo_write" in third_tools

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
        assert "Unknown tool" in (ends["todo_write"].result.error or "")

        second_tools = {t["function"]["name"] for t in llm.tools_history[1]}
        assert "propose_plan" in second_tools
        assert "todo_write" not in second_tools


class TestModeDisplayLabel:
    """Unit tests for AgentMode.display_label."""

    def test_execute_label(self):
        """IDLE, EXECUTING, and FINISHED all return EXECUTE."""
        assert AgentMode.IDLE.display_label == "EXECUTE"
        assert AgentMode.EXECUTING.display_label == "EXECUTE"
        assert AgentMode.FINISHED.display_label == "EXECUTE"

    def test_plan_label(self):
        """The PLAN mode returns PLAN."""
        assert AgentMode.PLAN.display_label == "PLAN"

    def test_all_modes_have_label(self):
        """Every AgentMode has a non-empty display label."""
        for mode in AgentMode:
            assert mode.display_label in ("EXECUTE", "PLAN")


class TestPermissionMode:
    """Permission gating via the shared :class:`PermissionManager`."""

    # ------------------------------------------------------------------
    # Unit tests — PermissionManager
    # ------------------------------------------------------------------

    def test_default_is_manual(self):
        from toddler.tools.policy import PermissionManager
        mgr = PermissionManager()
        assert mgr.mode == PermissionMode.MANUAL

    def test_set_mode_persists(self):
        from toddler.tools.policy import PermissionManager
        mgr = PermissionManager()
        mgr.set_mode(PermissionMode.AUTO)
        assert mgr.mode == PermissionMode.AUTO

    @pytest.mark.parametrize(
        ("mode", "perm", "scope", "expected"),
        [
            # Workspace files: the tiers as they have always been.
            (PermissionMode.MANUAL, Permission.READ, FileScope.WORKSPACE, Decision.ALLOW),
            (PermissionMode.MANUAL, Permission.SHELL_SAFE, FileScope.WORKSPACE, Decision.ALLOW),
            (PermissionMode.MANUAL, Permission.WRITE, FileScope.WORKSPACE, Decision.ASK),
            (
                PermissionMode.MANUAL,
                Permission.SHELL_DANGEROUS,
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            (PermissionMode.AUTO, Permission.READ, FileScope.WORKSPACE, Decision.ALLOW),
            (PermissionMode.AUTO, Permission.WRITE, FileScope.WORKSPACE, Decision.ALLOW),
            (
                PermissionMode.AUTO,
                Permission.SHELL_DANGEROUS,
                FileScope.WORKSPACE,
                Decision.ASK,
            ),
            # Outside the workspace nothing is automatic, AUTO included.
            (PermissionMode.MANUAL, Permission.READ, FileScope.EXTERNAL, Decision.ASK),
            (PermissionMode.AUTO, Permission.READ, FileScope.EXTERNAL, Decision.ASK),
            (PermissionMode.AUTO, Permission.WRITE, FileScope.EXTERNAL, Decision.ASK),
            (
                PermissionMode.AUTO,
                Permission.SHELL_SAFE,
                FileScope.EXTERNAL,
                Decision.ASK,
            ),
            # A restricted path is refused at every tier, in every mode —
            # no approval lifts it.
            (PermissionMode.MANUAL, Permission.READ, FileScope.RESTRICTED, Decision.DENY),
            (PermissionMode.AUTO, Permission.READ, FileScope.RESTRICTED, Decision.DENY),
            (PermissionMode.AUTO, Permission.WRITE, FileScope.RESTRICTED, Decision.DENY),
            (
                PermissionMode.AUTO,
                Permission.SHELL_SAFE,
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
            (
                PermissionMode.AUTO,
                Permission.SHELL_DANGEROUS,
                FileScope.RESTRICTED,
                Decision.DENY,
            ),
        ],
    )
    def test_decide(self, mode, perm, scope, expected):
        from toddler.tools.policy import PermissionManager
        mgr = PermissionManager(mode)
        assert mgr.decide(perm, scope) is expected

    @pytest.mark.parametrize(
        ("perm", "expected"),
        [
            (Permission.READ, False),
            (Permission.SHELL_SAFE, False),
            (Permission.WRITE, True),
            (Permission.SHELL_DANGEROUS, True),
        ],
    )
    def test_is_mutating(self, perm, expected):
        """The tiers the executor checkpoints a call of — the loop reads
        this answer off the tier it classified the call with."""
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
            cli, ConfirmResult(decision="deny", choice_index=1),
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
                choice_index=2,
            ),
            ConfirmResult(decision="approve", choice_index=0),
        )

        assert renderer.calls.count("confirm") == 2
        assert renderer.calls.count("on_pause_content") == 2
        # Opening start(), the feedback reset, and the approval reset.
        assert renderer.calls.count("start") == 3
        assert llm.call_count == 3
        assert "on_agent_finished" in renderer.calls

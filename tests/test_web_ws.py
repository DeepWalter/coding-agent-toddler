"""WebSocket protocol tests — hello, turns, approvals, cancel, plans.

Turn flows run against real :class:`SessionManager` components with a
mock LLM provider injected through ``create_app(..., llm=...)`` — no
network.  TestClient runs the app in a portal thread, so the runner task
lives there and the sync ``receive_json`` calls from the test thread are
safe.
"""

from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from tests.mocks import (
    SlowStreamLLM,
    ask_user_response,
    make_mock_llm,
    pause_on_write,
    propose_plan_response,
    reasoning_response,
    text_response,
    tool_use_response,
)
from toddler.cli.commands import CommandResult
from toddler.config.settings import Settings
from toddler.llm import LLMResponse, Message, MessageBlock, TokenUsage
from toddler.session.models import MAX_TITLE_LENGTH
from toddler.session.state_machine import SessionMode
from toddler.tools.base import AgentMode
from toddler.tools.builtin.plan import Plan
from toddler.web.app import create_app

# ============================================================================
# Helpers
# ============================================================================


#: What every web test's settings start from.  The slot specs and the
#: effort tier reach the UI through the session's turn config, so leaving
#: them unset would let an ambient ``TODDLER_*`` setting or
#: ``DEEPSEEK_MODEL`` — ``~/.toddler/.env`` is loaded at import — decide
#: what a frame assertion sees.  ``pro`` is retargeted so the live slot is
#: answerable by spec alone; ``default`` and ``flash`` name the same id, as
#: they do on a fresh install, which is the case ``model_slot`` exists to
#: tell apart.
_PINNED_SETTINGS = {
    "model": "pro",
    "model_default": "deepseek-flash",
    "model_pro": "test-model",
    "model_flash": "deepseek-flash",
    "reasoning_effort": "high",
}


def _app(tmp_path, llm, **overrides):
    """An app with a tmp session dir, tmp repo root, and the mock LLM.

    Keyed on :data:`_PINNED_SETTINGS`; an override pins one of them
    differently for a single test.
    """
    settings = Settings(
        session_dir=tmp_path, **{**_PINNED_SETTINGS, **overrides},
    )
    return create_app(settings, repo_root=tmp_path, llm=llm)


def _wait_for(ws, expected_type: str, max_frames: int = 50) -> dict:
    """Drain frames until one of *expected_type* arrives.

    Acks and runner-broadcast events travel on different tasks, so their
    arrival order is not deterministic — helpers must skip unrelated
    frames rather than assume a fixed sequence.
    """
    for _ in range(max_frames):
        frame = ws.receive_json()
        if frame["type"] == expected_type:
            return frame
    raise AssertionError(f"no {expected_type!r} frame received")


def _wait_until(predicate, timeout: float = 5.0) -> None:
    """Poll *predicate* from the test thread (the app runs on a portal
    thread, so the runner's state flips asynchronously)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met within timeout")


def _questions() -> list[dict]:
    return [{
        "title": "Storage",
        "content": "Where should sessions live?",
        "choices": [
            {"title": "SQLite", "content": "One file, no server."},
            {"title": "Redis", "content": "Shared storage."},
        ],
    }]


def _collect_until(ws, wanted: str, max_frames: int = 100) -> list[dict]:
    """Collect frames until *wanted* arrives, preserving the rest for
    assertions — acks and broadcasts race, so a test must not assume an
    order between them."""
    frames: list[dict] = []
    for _ in range(max_frames):
        frame = ws.receive_json()
        frames.append(frame)
        if frame["type"] == wanted:
            return frames
    raise AssertionError(f"no {wanted!r} frame received")


def _plan() -> Plan:
    return Plan(
        title="Refactor thing",
        markdown=(
            "## Plan: Refactor thing\n\n"
            "1. Read the code\n"
            "2. Edit the code"
        ),
    )


# ============================================================================
# Hello + full turn stream
# ============================================================================


class TestTurnStream:
    def test_hello_then_full_turn(self, tmp_path):
        llm = make_mock_llm(text_response("Hello from the agent."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello"
            assert hello["busy"] is False
            assert hello["paused"] is None
            assert hello["messages"] == []
            assert hello["session"]["model"] == "test-model"
            assert hello["session"]["permission_mode"] == "manual"
            assert hello["session"]["gating_editable"] is True
            assert hello["session"]["cwd"] == str(tmp_path)
            assert hello["conversation"]["sequence_num"] == 1

            ws.send_json({"cmd": "turn", "input": "hi"})
            frames = [ws.receive_json() for _ in range(7)]
            # The classification and finish transitions each broadcast a
            # session_info (mode_label, gating, permission) — a no-op for
            # a simple turn, but the same push the plan workflow needs.
            assert [f["type"] for f in frames] == [
                "turn_started",
                "state",
                "session_info",
                "content_delta",
                "agent_finished",
                "session_info",
                "state",
            ]
            assert frames[1] == {"type": "state", "busy": True}
            assert frames[3] == {
                "type": "content_delta",
                "text_delta": "Hello from the agent.",
            }
            assert frames[4]["reason"] == "LLM finished its turn."
            assert frames[4]["usage"] == {
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "reasoning_tokens": 0,
            }
            assert frames[6] == {"type": "state", "busy": False}

    def test_hello_replays_transcript_after_turn(self, tmp_path):
        llm = make_mock_llm(text_response("Hello there."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "hi"})
                # Drain until the turn fully completes.
                while True:
                    frame = ws.receive_json()
                    if frame["type"] == "state" and frame["busy"] is False:
                        break

            # Reconnect — the transcript replays from SQLite.  The
            # context injects a system prompt at turn start and save()
            # persists it too (CLI parity), but it is scaffolding, not
            # transcript — the replay skips it, so the console shows
            # user + assistant only.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                msgs = hello["messages"]
                assert [m["role"] for m in msgs] == [
                    "user", "assistant",
                ]
                assert msgs[0] == {"role": "user", "content": "hi"}
                assert msgs[1]["content"] == "Hello there."

    def test_replay_never_carries_a_request_reminder(self, tmp_path):
        """The live todo reminder rides the request, not the transcript:
        a reconnecting tab must not receive it from storage."""
        llm = make_mock_llm(
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "Keep me", "status": "pending"}]},
                tool_id="todo-1",
            ),
            text_response("Working."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "track it"})
                while True:
                    frame = ws.receive_json()
                    if frame["type"] == "state" and frame["busy"] is False:
                        break

            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                assert "<system-reminder>" not in json.dumps(hello)
                assert hello["todos"] == [
                    {"content": "Keep me", "status": "pending"},
                ]

    def test_a_new_turn_broadcasts_the_empty_todo_list(self, tmp_path):
        """The idle list is a display-only snapshot: the next turn starts
        empty and every client is told, so the panel clears."""
        llm = make_mock_llm(
            tool_use_response(
                "todo_write",
                {"todos": [{"content": "Keep me", "status": "pending"}]},
                tool_id="todo-1",
            ),
            text_response("Working."),
            text_response("Next."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "track it"})
                while True:
                    frame = ws.receive_json()
                    if frame["type"] == "state" and frame["busy"] is False:
                        break

                ws.send_json({"cmd": "turn", "input": "next"})
                empty = _wait_for(ws, "todo_update")
                assert empty["todos"] == []
                while True:
                    frame = ws.receive_json()
                    if frame["type"] == "state" and frame["busy"] is False:
                        break

            # A reconnect after the reset sees the cleared snapshot.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                assert hello["todos"] == []

    def test_hello_replays_tool_card_after_turn(self, tmp_path):
        out = tmp_path / "out.txt"
        llm = make_mock_llm(
            pause_on_write(str(out)),
            text_response("Done."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "write it"})
                # The gate holds the call before it runs, so the card is
                # told there is nothing to open yet — the file this write
                # is about to create does not exist.
                start = _wait_for(ws, "tool_call_start")
                assert start["path_is_file"] is False
                _wait_for(ws, "agent_paused")
                ws.send_json({
                    "cmd": "answer_tool", "tool_id": "call_write",
                    "answers": [{"choice": 0}],
                })
                # The live card is handed the file the call was about, in
                # both spellings: the tool wrote an absolute path, and the
                # browser opens the root-relative one and hovers the other.
                end = _wait_for(ws, "tool_call_end")
                # …and the same frame is serialized after the call ran, so
                # by now the file is there and the title is a control.
                assert end["path_is_file"] is True
                assert end["path"] == "out.txt"
                assert end["path_abs"] == str(out)
                _wait_for(ws, "agent_finished")

            # Reconnect — the foldable tool card replays from storage as
            # a closed block shaped like tool_call_end.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                msgs = hello["messages"]
                assert [m["role"] for m in msgs] == [
                    "user", "tool", "assistant",
                ]
                tool = msgs[1]
                assert tool["tool_id"] == "call_write"
                assert tool["tool_name"] == "write_file"
                assert tool["input"] == {
                    "file_path": str(out), "content": "hello",
                }
                # Recomputed from the stored input, not replayed: the
                # transcript keeps no resolved path, and the replayed card
                # has to open (and name) what the live one did.
                assert tool["path"] == "out.txt"
                assert tool["path_abs"] == str(out)
                # Recomputed against the disk as it is now, which is how a
                # replayed card knows the write's file is there.
                assert tool["path_is_file"] is True
                assert tool["result"]["success"] is True
                assert tool["result"]["output"] is not None
                assert tool["result"]["error"] is None


# ============================================================================
# Busy rejection
# ============================================================================


class TestBusyRejection:
    def test_turn_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            paused = _wait_for(ws, "agent_paused")
            # A write asks about the file it would touch, and carries no
            # description param — so the file's path is the card's line
            # about the call.
            assert paused["prompt"] == {
                "title": "Allow write this file?",
                "content": None,
                "description": str(tmp_path / "out.txt"),
                "choices": {
                    "type": "single",
                    "data": [
                        {"title": "Approve", "level": "approve"},
                        {"title": "Deny", "level": "deny"},
                        {
                            "title": "Tell Toddler what to do instead",
                            "level": "feedback",
                        },
                    ],
                },
                "content_format": "plain",
            }

            ws.send_json({"cmd": "turn", "input": "second turn"})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "busy",
                "message": "A turn is already running.",
            }

            # Clean up so the runner isn't left paused.
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")


# ============================================================================
# Tool approval / denial
# ============================================================================


class TestToolApproval:
    def test_approve_unblocks_paused_tool(self, tmp_path):
        out = tmp_path / "out.txt"
        llm = make_mock_llm(
            pause_on_write(str(out)),
            text_response("Done writing."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write it"})
            paused = _wait_for(ws, "agent_paused")
            assert paused["prompt"]["choices"] == {
                "type": "single",
                "data": [
                    {"title": "Approve", "level": "approve"},
                    {"title": "Deny", "level": "deny"},
                    {"title": "Tell Toddler what to do instead", "level": "feedback"},
                ],
            }

            ws.send_json({
                "cmd": "answer_tool", "tool_id": "call_write",
                "answers": [{"choice": 0}],
            })
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "answer_tool",
                "accepted": True,
            }

            end = _wait_for(ws, "tool_call_end")
            assert end["tool_name"] == "write_file"
            assert end["result"]["success"] is True
            # The tool really executed — the file is on disk.
            assert out.read_text() == "hello"

            finished = _wait_for(ws, "agent_finished")
            assert finished["reason"] == "LLM finished its turn."

    def test_deny_produces_denied_result(self, tmp_path):
        llm = make_mock_llm(
            pause_on_write(str(tmp_path / "out.txt")),
            text_response("Ok, I won't."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({
                "cmd": "answer_tool", "tool_id": "call_write",
                "answers": [{"choice": 1}],
            })
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "answer_tool",
                "accepted": True,
            }

            end = _wait_for(ws, "tool_call_end")
            assert end["result"]["success"] is False
            assert "denied" in end["result"]["error"].lower()

    def test_answering_when_not_paused_returns_false(self, tmp_path):
        llm = make_mock_llm(text_response("Hi"))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "answer_tool", "tool_id": "x",
                "answers": [{"choice": 0}],
            })
            ack = ws.receive_json()
            assert ack == {
                "type": "ack",
                "cmd": "answer_tool",
                "accepted": False,
            }

    def test_a_content_answer_when_not_paused_returns_false(self, tmp_path):
        llm = make_mock_llm(text_response("Hi"))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "answer_tool", "tool_id": "x",
                "answers": [{"choice": 0, "content": "no"}],
            })
            ack = ws.receive_json()
            assert ack == {
                "type": "ack",
                "cmd": "answer_tool",
                "accepted": False,
            }

    def test_answer_content_must_be_a_string(self, tmp_path):
        llm = make_mock_llm(text_response("Hi"))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "answer_tool", "tool_id": "x",
                "answers": [{"choice": 0, "content": 5}],
            })
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["code"] == "invalid_answers"


# ============================================================================
# Ask-user questions
# ============================================================================


class TestQuestions:
    """The ask-user pause (an agent_paused prompt with questions), the
    answer command, and its replay."""

    def test_answer_round_trip_and_replay(self, tmp_path):
        llm = make_mock_llm(
            ask_user_response(_questions()),
            text_response("Done"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                assert hello["paused"] is None

                ws.send_json({"cmd": "turn", "input": "ask"})
                asked = _wait_for(ws, "agent_paused")
                assert asked["tool_id"] == "call_ask"
                choices = asked["prompt"]["choices"]
                assert choices["type"] == "question"
                questions = choices["data"]
                assert questions[0]["title"] == "Storage"
                # The two model-authored choices plus the tool's Other row.
                assert len(questions[0]["choices"]) == 3
                assert questions[0]["choices"][-1] == {
                    "title": "Other",
                    "content": "",
                    "takes_input": True,
                }

                ws.send_json({
                    "cmd": "answer_tool",
                    "tool_id": "call_ask",
                    "answers": [{"choice": 1}],
                })
                frames = _collect_until(ws, "agent_finished")
                types = [frame["type"] for frame in frames]
                assert "ack" in types
                assert "tool_call_end" in types
                ack = next(f for f in frames if f["type"] == "ack")
                assert ack == {
                    "type": "ack",
                    "cmd": "answer_tool",
                    "accepted": True,
                }
                ended = next(
                    f for f in frames if f["type"] == "tool_call_end"
                )
                assert ended["tool_id"] == "call_ask"
                assert ended["tool_name"] == "ask_user"
                assert ended["result"]["success"] is True
                assert ended["result"]["metadata"]["answers"] == [
                    {"choice": 1, "content": None},
                ]
                assert not [
                    f for f in frames if f["type"] == "agent_paused"
                ]

                # The next model call received the chosen answer.
                tool_messages = [
                    message for message in llm.messages_history[-1]
                    if message.role == "tool"
                ]
                assert "Redis" in (
                    tool_messages[-1].blocks[-1].tool_result_content
                )

                _wait_until(lambda: not client.app.state.web.runner.busy)

            # A reload rebuilds the Q&A record as the tool card.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                entries = [
                    message for message in hello["messages"]
                    if message["role"] == "tool"
                    and message["tool_name"] == "ask_user"
                ]
                assert len(entries) == 1
                assert entries[0]["tool_id"] == "call_ask"
                assert (
                    entries[0]["input"]["questions"][0]["title"]
                    == "Storage"
                )
                assert entries[0]["result"]["metadata"]["answers"] == [
                    {"choice": 1, "content": None},
                ]

    def test_an_other_answer_carries_the_users_text(self, tmp_path):
        llm = make_mock_llm(
            ask_user_response(_questions()),
            text_response("Done"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "turn", "input": "ask"})
            asked = _wait_for(ws, "agent_paused")
            other = len(asked["prompt"]["choices"]["data"][0]["choices"]) - 1

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "call_ask",
                "answers": [{"choice": other, "content": "DuckDB"}],
            })
            frames = _collect_until(ws, "agent_finished")
            ended = next(
                frame for frame in frames
                if frame["type"] == "tool_call_end"
                and frame["tool_name"] == "ask_user"
            )
            assert ended["result"]["metadata"]["answers"] == [
                {"choice": other, "content": "DuckDB"},
            ]

            # What the user typed is what the next model call sees.
            tool_messages = [
                message for message in llm.messages_history[-1]
                if message.role == "tool"
            ]
            assert "DuckDB" in (
                tool_messages[-1].blocks[-1].tool_result_content
            )
            _wait_until(lambda: not client.app.state.web.runner.busy)

    def test_a_blank_other_or_text_on_a_plain_row_is_rejected(self, tmp_path):
        llm = make_mock_llm(
            ask_user_response(_questions()),
            text_response("Done"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "turn", "input": "ask"})
            asked = _wait_for(ws, "agent_paused")
            other = len(asked["prompt"]["choices"]["data"][0]["choices"]) - 1

            for answers in (
                [{"choice": other}],
                [{"choice": 0, "content": "DuckDB"}],
            ):
                ws.send_json({
                    "cmd": "answer_tool",
                    "tool_id": "call_ask",
                    "answers": answers,
                })
                ack = _wait_for(ws, "ack")
                assert ack["accepted"] is False

            # Still pending: a valid answer now settles it.
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "call_ask",
                "answers": [{"choice": 0}],
            })
            _collect_until(ws, "agent_finished")
            _wait_until(lambda: not client.app.state.web.runner.busy)

    def test_reconnect_while_asking_restores_the_card(self, tmp_path):
        llm = make_mock_llm(
            ask_user_response(_questions()),
            text_response("Done"),
        )
        app = _app(tmp_path, llm)
        with (
            TestClient(app) as client,
            client.websocket_connect("/ws") as first,
        ):
            first.receive_json()
            first.send_json({"cmd": "turn", "input": "ask"})
            _wait_for(first, "agent_paused")

            with client.websocket_connect("/ws") as second:
                hello = second.receive_json()
                assert hello["busy"] is True
                assert hello["paused"]["tool_id"] == "call_ask"
                assert (
                    hello["paused"]["prompt"]["choices"]["data"][0]["title"]
                    == "Storage"
                )

                second.send_json({
                    "cmd": "answer_tool",
                    "tool_id": "call_ask",
                    "answers": [{"choice": 0}],
                })
                second_frames = _collect_until(second, "agent_finished")
                assert any(
                    frame["type"] == "tool_call_end"
                    and frame["tool_name"] == "ask_user"
                    for frame in second_frames
                )

            first_frames = _collect_until(first, "agent_finished")
            assert any(
                frame["type"] == "tool_call_end"
                and frame["tool_name"] == "ask_user"
                for frame in first_frames
            )
            _wait_until(lambda: not client.app.state.web.runner.busy)

    def test_wrong_tool_id_keeps_the_ask_pending(self, tmp_path):
        llm = make_mock_llm(
            ask_user_response(_questions()),
            text_response("Done"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "turn", "input": "ask"})
            _wait_for(ws, "agent_paused")

            # An index outside the card is not an answer.
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "call_ask",
                "answers": [{"choice": 9}],
            })
            ack = _wait_for(ws, "ack")
            assert ack["accepted"] is False

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "wrong",
                "answers": [{"choice": 0}],
            })
            ack = _wait_for(ws, "ack")
            assert ack["accepted"] is False

            # Still pending: a valid answer now settles it.
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "call_ask",
                "answers": [{"choice": 1}],
            })
            frames = _collect_until(ws, "agent_finished")
            ended = next(
                frame for frame in frames
                if frame["type"] == "tool_call_end"
                and frame["tool_name"] == "ask_user"
            )
            assert ended["result"]["metadata"]["answers"] == [
                {"choice": 1, "content": None},
            ]

    def test_malformed_answers_get_an_error(self, tmp_path):
        llm = make_mock_llm(
            ask_user_response(_questions()),
            text_response("Done"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "turn", "input": "ask"})
            _wait_for(ws, "agent_paused")

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "call_ask",
                "answers": "nope",
            })
            error = _wait_for(ws, "error")
            assert error["code"] == "invalid_answers"

            # Clean up so the turn is not left waiting.
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "call_ask",
                "answers": [{"choice": 0}],
            })
            _collect_until(ws, "agent_finished")

    def test_last_watcher_leaves_and_the_turn_cancels(self, tmp_path):
        llm = make_mock_llm(ask_user_response(_questions()))
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()
                ws.send_json({"cmd": "turn", "input": "ask"})
                _wait_for(ws, "agent_paused")
                # Exit without answering: nobody can answer, so the
                # stranded-answer guard must cancel the turn.
            state = client.app.state.web
            _wait_until(lambda: not state.runner.busy)
            assert state.runner.paused_snapshot is None

    def test_cancel_while_asking(self, tmp_path):
        llm = make_mock_llm(ask_user_response(_questions()))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"cmd": "turn", "input": "ask"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "cancel"})
            frames = []
            for _ in range(12):
                frame = ws.receive_json()
                frames.append(frame)
                if frame["type"] == "state" and frame["busy"] is False:
                    break
            assert "turn_cancelled" in [f["type"] for f in frames]
            assert client.app.state.web.runner.paused_snapshot is None


# ============================================================================
# Cancel
# ============================================================================


class TestCancel:
    def test_cancel_mid_turn(self, tmp_path):
        """Cancelling a paused call settles its card live with the same
        cancelled result a reloaded transcript replays — the live card
        must not be the one place the OUT row is missing."""
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "write"})
                _wait_for(ws, "agent_paused")

                ws.send_json({"cmd": "cancel"})
                # Frames arrive in any task order: the ack; the repaired
                # card's tool_call_end (the cancellation result the saved
                # transcript replays, so a reload matches the live card);
                # the turn_cancelled broadcast; a session_info (the mode
                # intent survives — pill unfrozen); and the busy reset.
                # The finish reconciliation may push a second
                # session_info, so drain until the busy reset.
                frames = []
                for _ in range(10):
                    frame = ws.receive_json()
                    frames.append(frame)
                    if frame["type"] == "state" and frame["busy"] is False:
                        break
                assert {
                    "type": "ack", "cmd": "cancel", "accepted": True,
                } in frames
                ends = [f for f in frames if f["type"] == "tool_call_end"]
                assert len(ends) == 1
                assert ends[0]["tool_id"] == "call_write"
                assert ends[0]["result"]["success"] is False
                assert "cancelled" in ends[0]["result"]["error"].lower()
                live_error = ends[0]["result"]["error"]
                assert "turn_cancelled" in [f["type"] for f in frames]
                states = [f for f in frames if f["type"] == "state"]
                assert any(f["busy"] is False for f in states)
                infos = [f for f in frames if f["type"] == "session_info"]
                assert any(
                    f["session"]["mode_label"] == "MANUAL"
                    and f["session"]["gating_editable"] is True
                    for f in infos
                )

            # The reload replay carries the identical result.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                tools = [
                    m for m in hello["messages"] if m["role"] == "tool"
                ]
                assert len(tools) == 1
                assert tools[0]["tool_id"] == "call_write"
                assert tools[0]["result"]["success"] is False
                assert tools[0]["result"]["error"] == live_error

    def test_paused_turn_auto_cancels_when_last_watcher_leaves(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "write"})
                _wait_for(ws, "agent_paused")
                # Exit the context without answering — the stranded
                # approval must not hang forever.
            state = client.app.state.web
            _wait_until(lambda: not state.runner.busy)
            assert state.runner.paused_snapshot is None

    def test_cancel_persists_messages_without_next_turn(self, tmp_path):
        """A cancelled turn is persisted immediately — the repair
        (partial output + cancellation marker) survives a reconnect
        before any next turn runs."""
        llm = SlowStreamLLM("Partial response that never finishes")
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "explain"})
                _wait_for(ws, "content_delta")
                ws.send_json({"cmd": "cancel"})
                _wait_for(ws, "ack")
                _wait_for(ws, "turn_cancelled")
                # busy:false is broadcast from the runner's finally,
                # after cancel_turn() has persisted the repair.
                assert _wait_for(ws, "state")["busy"] is False

            # Reconnect — the transcript replays from SQLite.  The
            # cancelled turn is there (user input, partial assistant
            # text, cancellation marker) even though no next turn ran.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                msgs = hello["messages"]
                assert [m["role"] for m in msgs] == [
                    "user", "assistant", "user",
                ]
                assert msgs[0]["content"] == "explain"
                assert "Partial" in msgs[1]["content"]
                assert "never finishes" not in msgs[1]["content"]
                assert msgs[2]["content"] == (
                    "[The previous turn was cancelled by the user.]"
                )
                # The marker is tagged at replay so the frontend renders a
                # fold line instead of a user bubble; real entries stay bare.
                assert msgs[2]["fold"] == "cancelled"
                assert "fold" not in msgs[0]


# ============================================================================
# Multi-tab: resume a pending approval from a second connection
# ============================================================================


class TestMultiTab:
    def test_reconnect_while_paused_shows_pending_prompt(self, tmp_path):
        llm = make_mock_llm(
            pause_on_write(str(tmp_path / "out.txt")),
            text_response("Done."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as watcher:
            watcher.receive_json()  # hello
            watcher.send_json({"cmd": "turn", "input": "write"})
            _wait_for(watcher, "agent_paused")

            # A second tab connects mid-approval: hello carries the
            # pending prompt (busy + paused snapshot).
            with client.websocket_connect("/ws") as tab2:
                hello2 = tab2.receive_json()
                assert hello2["busy"] is True
                assert hello2["paused"]["type"] == "agent_paused"
                assert hello2["paused"]["prompt"]["title"] == (
                    "Allow write this file?"
                )
                assert hello2["paused"]["prompt"]["description"] == (
                    str(tmp_path / "out.txt")
                )

                tab2.send_json({
                    "cmd": "answer_tool", "tool_id": "call_write",
                    "answers": [{"choice": 0}],
                })
                ack = _wait_for(tab2, "ack")
                assert ack["accepted"] is True

            # The original tab still sees the turn complete.
            end = _wait_for(watcher, "tool_call_end")
            assert end["result"]["success"] is True


# ============================================================================
# Plan flow
# ============================================================================


class TestPlanFlow:
    def test_plan_approve_acks_and_executes(self, tmp_path):
        llm = make_mock_llm(
            propose_plan_response(_plan()),
            text_response("Executing plan."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            paused = _wait_for(ws, "agent_paused")
            assert paused["tool_id"] == "plan-1"
            prompt = paused["prompt"]
            assert prompt["title"] == "Approve this plan?"
            assert prompt["description"] == "Refactor thing"
            assert prompt["content"].startswith("## Plan: Refactor thing")
            assert prompt["content_format"] == "markdown"
            # The plan asks with the ordinary gate rows plus the
            # run-automatic approval.
            assert [row["level"] for row in prompt["choices"]["data"]] == [
                "approve", "approve_auto", "deny", "feedback",
            ]

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 0}],
            })
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "answer_tool",
                "accepted": True,
            }

            # Execution phase runs the approved plan.
            finished = _wait_for(ws, "agent_finished")
            assert finished["reason"] == "LLM finished its turn."

    def test_plan_approve_auto_switches_gating(self, tmp_path):
        """Answering the auto row flips the session to AUTO, and the
        next session_info frame carries it."""
        llm = make_mock_llm(
            propose_plan_response(_plan()),
            text_response("Executing plan."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            paused = _wait_for(ws, "agent_paused")
            levels = [
                row["level"] for row in paused["prompt"]["choices"]["data"]
            ]
            auto_index = levels.index("approve_auto")

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": auto_index}],
            })
            ack = _wait_for(ws, "ack")
            assert ack["accepted"] is True

            for _ in range(10):
                info = _wait_for(ws, "session_info")
                if info["session"]["permission_mode"] == "auto":
                    break
            else:
                raise AssertionError("no AUTO session_info")
            _wait_for(ws, "agent_finished")

            mgr = client.app.state.web.session_mgr
            assert mgr.permission_mode.value == "auto"

    def test_forced_plan_turn_broadcasts_plan_mode_state(self, tmp_path):
        """A plan turn pushes session_info so the frontend's badge/pill
        follow the state machine mid-turn."""
        llm = make_mock_llm(
            propose_plan_response(_plan()),
            text_response("Executing plan."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["session"]["mode_label"] == "MANUAL"

            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })

            # Beginning in plan mode broadcasts the new label.
            info = _wait_for(ws, "session_info")
            assert info["session"]["mode_label"] == "PLAN"
            assert info["session"]["gating_editable"] is False

            _wait_for(ws, "agent_paused")
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 0}],
            })
            _wait_for(ws, "ack")
            _wait_for(ws, "agent_finished")

            # The finish transition returns the pill/badge to idle state.
            info = _wait_for(ws, "session_info")
            assert info["session"]["mode_label"] == "MANUAL"
            assert info["session"]["gating_editable"] is True

    def test_tool_driven_entry_broadcasts_plan_state(self, tmp_path):
        """A model-initiated switch pushes the plan label and freezes
        gating before the proposal pause."""
        llm = make_mock_llm(
            tool_use_response("enter_plan_mode", {}),
            propose_plan_response(_plan()),
            text_response("Executing plan."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["session"]["mode_label"] == "MANUAL"

            ws.send_json({"cmd": "turn", "input": "fix a typo"})

            # The turn starts executing, then the entry call switches it;
            # wait for the PLAN frame, not the startup one.
            for _ in range(10):
                info = _wait_for(ws, "session_info")
                if info["session"]["mode_label"] == "PLAN":
                    break
            else:
                raise AssertionError("no PLAN session_info")
            assert info["session"]["gating_editable"] is False
            assert info["session"]["permission_mode"] == "manual"

            _wait_for(ws, "agent_paused")
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 0}],
            })
            _wait_for(ws, "ack")
            _wait_for(ws, "agent_finished")

    def test_cancel_plan_turn_keeps_plan_mode(self, tmp_path):
        """Cancelling a plan turn keeps the open plan — the next message
        still plans.  The frozen gate control unfreezes once the lock is
        free, because picking manual/auto is how the user leaves."""
        llm = make_mock_llm(
            propose_plan_response(_plan()),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            # Frozen while the plan awaits approval.
            info = _wait_for(ws, "session_info")
            assert info["session"]["mode_label"] == "PLAN"
            assert info["session"]["gating_editable"] is False
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "cancel"})
            # Any order: the ack, the cancel's session_info, the
            # turn_cancelled broadcast, and the busy reset.
            frames = []
            for _ in range(6):
                frame = ws.receive_json()
                frames.append(frame)
                if frame["type"] == "state" and frame["busy"] is False:
                    break
            assert "turn_cancelled" in [f["type"] for f in frames]

            # The plan survives the cancel; the idle gate is editable.
            info = _wait_for(ws, "session_info")
            assert info["session"]["mode_label"] == "PLAN"
            assert info["session"]["gating_editable"] is True
            mgr = client.app.state.web.session_mgr
            assert mgr.agent_mode is AgentMode.PLAN

    def test_denied_plan_resumes_on_the_next_turn(self, tmp_path):
        """A denied plan leaves the machine in PLAN, so a plain message
        (no force_plan, no /plan) proposes again."""
        llm = make_mock_llm(
            propose_plan_response(_plan(), tool_id="plan-1"),
            propose_plan_response(
                Plan(title="Revised", markdown="## Revised\n\n1. Go."),
                tool_id="plan-2",
            ),
            text_response("Executing."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            paused = _wait_for(ws, "agent_paused")
            assert paused["tool_id"] == "plan-1"
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            finished = _wait_for(ws, "agent_finished")
            assert finished["reason"] == "Plan rejected by user."

            # No force_plan: the open plan resumes for the new message.
            ws.send_json({"cmd": "turn", "input": "continue"})
            paused = _wait_for(ws, "agent_paused")
            assert paused["tool_id"] == "plan-2"

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-2",
                "answers": [{"choice": 0}],
            })
            _wait_for(ws, "ack")
            _wait_for(ws, "agent_finished")

    def test_set_mode_leaves_an_idle_open_plan(self, tmp_path):
        """After a rejected plan the idle pill is editable, and picking
        auto leaves plan mode — the same exit as /mode auto."""
        llm = make_mock_llm(propose_plan_response(_plan()))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            _wait_for(ws, "agent_finished")

            # The end-of-turn refresh lifts the freeze on the open plan.
            for _ in range(10):
                info = _wait_for(ws, "session_info")
                if info["session"]["gating_editable"] is True:
                    break
            assert info["session"]["mode_label"] == "PLAN"

            ws.send_json({"cmd": "set_mode", "mode": "auto"})
            ack = _wait_for(ws, "ack")
            assert ack["accepted"] is True
            mgr = client.app.state.web.session_mgr
            assert mgr.permission_mode.value == "auto"
            assert (
                mgr.agent_mode is AgentMode.EXECUTE
            )
            # Leave-plan and the gating flip each broadcast; wait for the
            # frame that carries both.
            for _ in range(10):
                info = _wait_for(ws, "session_info")
                if info["session"]["permission_mode"] == "auto":
                    break
            assert info["session"]["mode_label"] == "AUTO"
            assert info["session"]["gating_editable"] is True

    def test_cancel_appends_marker_to_next_turn_context(self, tmp_path):
        """A cancelled turn leaves a marker in the context — the next
        turn's LLM call knows the previous turn was cut short."""
        llm = make_mock_llm(
            propose_plan_response(_plan()),
            text_response("Continuing."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "ack")
            _wait_for(ws, "turn_cancelled")

            # The next turn's first LLM call sees the marker.
            ws.send_json({"cmd": "turn", "input": "continue anyway"})
            _wait_for(ws, "content_delta")

            call = llm.messages_history[-1]
            assert any(
                m.content == "[The previous turn was cancelled by the user.]"
                for m in call
            )
            # The cancelled turn's own messages are still there — the
            # model can continue from them.
            assert [m.role for m in call].count("user") >= 2

    def test_cancel_answers_pending_tool_call_in_next_turn_context(self, tmp_path):
        """A cancel while paused on a tool approval leaves a dangling
        assistant tool_use — the repair answers it with a cancelled
        tool_result, so the next turn's LLM call sees a valid pair."""
        llm = make_mock_llm(
            pause_on_write(str(tmp_path / "out.txt")),
            text_response("Continuing."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "ack")
            _wait_for(ws, "turn_cancelled")

            ws.send_json({"cmd": "turn", "input": "continue anyway"})
            _wait_for(ws, "content_delta")

            call = llm.messages_history[-1]
            tool_msgs = [m for m in call if m.role == "tool"]
            assert len(tool_msgs) == 1
            assert all(
                b.type == "tool_result"
                and b.is_error is True
                and "cancelled" in b.tool_result_content
                for b in tool_msgs[0].blocks
            )
            # The assistant message with the tool_use survives intact,
            # immediately before the answering tool message.
            idx = call.index(tool_msgs[0])
            assert call[idx - 1].role == "assistant"
            assert any(b.type == "tool_use" for b in call[idx - 1].blocks)
            # The marker is still there so the model knows the turn was
            # cut short, not finished.
            assert any(
                m.content == "[The previous turn was cancelled by the user.]"
                for m in call
            )

    def test_cancel_mid_stream_keeps_partial_text_in_next_turn(self, tmp_path):
        """A cancel while the LLM is streaming text keeps the partial
        output in the context — the next turn's LLM call sees it."""
        llm = SlowStreamLLM("Partial response that never finishes")
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "explain"})
            _wait_for(ws, "content_delta")

            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "ack")
            _wait_for(ws, "turn_cancelled")

            ws.send_json({"cmd": "turn", "input": "continue"})
            _wait_for(ws, "content_delta")

            call = llm.messages_history[-1]
            assistant_msgs = [m for m in call if m.role == "assistant"]
            # The partial output survived the cancel…
            assert any("Partial" in m.content for m in assistant_msgs)
            # …but the stream was cut off before the end.
            assert all("never finishes" not in m.content for m in assistant_msgs)
            # And the marker is there so the model knows the turn was
            # cut short, not finished.
            assert any(
                m.content == "[The previous turn was cancelled by the user.]"
                for m in call
            )

    def test_plan_reject_acks_and_finishes(self, tmp_path):
        llm = make_mock_llm(
            propose_plan_response(_plan()),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "answer_tool",
                "accepted": True,
            }

            finished = _wait_for(ws, "agent_finished")
            assert finished["reason"] == "Plan rejected by user."
            # The proposal was the only request: the denial ends the turn
            # before another LLM call.
            assert llm.call_count == 1

            # A rejected plan leaves the plan open for the next message.
            for _ in range(10):
                info = _wait_for(ws, "session_info")
                if info["session"]["gating_editable"] is True:
                    break
            assert info["session"]["mode_label"] == "PLAN"


# ============================================================================
# Plan reconnect: a pending plan approval survives in hello
# ============================================================================


class TestPlanReconnect:
    def test_second_tab_sees_pending_plan(self, tmp_path):
        llm = make_mock_llm(
            propose_plan_response(_plan()),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as watcher:
            watcher.receive_json()  # hello
            watcher.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(watcher, "agent_paused")

            # A second tab connects while the plan waits for approval:
            # hello carries the pause, whose prompt holds the document.
            with client.websocket_connect("/ws") as tab2:
                hello2 = tab2.receive_json()
                assert hello2["busy"] is True
                assert hello2["paused"]["type"] == "agent_paused"
                assert hello2["paused"]["tool_id"] == "plan-1"
                assert hello2["paused"]["prompt"]["content_format"] == (
                    "markdown"
                )
                assert hello2["paused"]["prompt"]["content"].startswith(
                    "## Plan: "
                )
                # The pill is frozen while the plan awaits approval.
                assert hello2["session"]["gating_editable"] is False

                tab2.send_json({
                    "cmd": "answer_tool",
                    "tool_id": "plan-1",
                    "answers": [{"choice": 0}],
                })
                ack = _wait_for(tab2, "ack")
                assert ack == {
                    "type": "ack",
                    "cmd": "answer_tool",
                    "accepted": True,
                }

            # The original tab still sees the turn complete.
            finished = _wait_for(watcher, "agent_finished")
            assert finished["reason"] == "LLM finished its turn."

    def test_second_tab_joins_mid_execution_with_todos(self, tmp_path):
        llm = make_mock_llm(
            propose_plan_response(_plan()),
            # Progress is the todo list now — call todo_write to stream a
            # todo_update during execution.
            tool_use_response(
                "todo_write",
                {"todos": [
                    {"content": "First thing", "status": "in_progress"},
                ]},
                tool_id="call_todo",
            ),
            pause_on_write(str(tmp_path / "out.txt")),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as watcher:
            watcher.receive_json()  # hello
            watcher.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(watcher, "agent_paused")
            watcher.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 0}],
            })
            # Execution: todo_write (READ — no pause under MANUAL) lands
            # the current list; the write step then parks the turn.
            _wait_for(watcher, "todo_update")
            _wait_for(watcher, "agent_paused")

            with client.websocket_connect("/ws") as tab2:
                hello2 = tab2.receive_json()
                assert hello2["busy"] is True
                assert hello2["todos"] == [{
                    "content": "First thing",
                    "status": "in_progress",
                }]
                # The paused write tool is still answerable from the new
                # tab.
                assert hello2["paused"]["type"] == "agent_paused"

                tab2.send_json({
                    "cmd": "answer_tool", "tool_id": "call_write",
                    "answers": [{"choice": 0}],
                })
                _wait_for(tab2, "ack")

            _wait_for(watcher, "agent_finished")

    def test_plan_wait_auto_cancels_when_last_watcher_leaves(self, tmp_path):
        llm = make_mock_llm(
            propose_plan_response(_plan()),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({
                    "cmd": "turn",
                    "input": "refactor thing",
                    "force_plan": True,
                })
                _wait_for(ws, "agent_paused")
                # Exit the context without answering — the stranded plan
                # approval must not hang forever.
            state = client.app.state.web
            _wait_until(lambda: not state.runner.busy)
            assert state.runner.paused_snapshot is None


# ============================================================================
# Session management: new conversation + session switching
# ============================================================================


class TestSessionManagement:
    def test_new_conversation_acks_and_broadcasts_empty_replay(self, tmp_path):
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            ws.send_json({"cmd": "new_conversation"})
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "new_conversation",
                "accepted": True,
            }
            # Every tab gets a full hello replay of the new conversation.
            replay = _wait_for(ws, "hello")
            assert replay["conversation"]["sequence_num"] == 2
            assert replay["messages"] == []

    def test_new_conversation_leaves_an_open_plan(self, tmp_path):
        """A plan left open by a rejected proposal does not follow the
        user into a new conversation."""
        llm = make_mock_llm(propose_plan_response(_plan()))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            _wait_for(ws, "agent_finished")

            ws.send_json({"cmd": "new_conversation"})
            _wait_for(ws, "ack")
            replay = _wait_for(ws, "hello")
            assert replay["session"]["mode_label"] == "MANUAL"
            assert replay["session"]["gating_editable"] is True
            mgr = client.app.state.web.session_mgr
            assert (
                mgr.agent_mode is AgentMode.EXECUTE
            )

    def test_switch_session_between_sessions_replays_history(self, tmp_path):
        llm = make_mock_llm(
            text_response("Hello from session one."),
            text_response("Hello from session two."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            session_a = ws.receive_json()["session"]["id"]

            # A second session exists in the DB (created via REST).
            resp = client.post("/api/sessions", json={"title": "other"})
            assert resp.status_code == 201
            session_b = resp.json()["id"]

            # A turn in session A.
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            # Switch to B — the replay is B's (empty) transcript.
            ws.send_json({"cmd": "switch_session", "session_id": session_b})
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "switch_session",
                "accepted": True,
            }
            replay = _wait_for(ws, "hello")
            assert replay["session"]["id"] == session_b
            assert replay["messages"] == []

            # A turn in B, then switch back — A's history replays.
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")
            ws.send_json({"cmd": "switch_session", "session_id": session_a})
            replay = _wait_for(ws, "hello")
            assert replay["session"]["id"] == session_a
            contents = [m["content"] for m in replay["messages"]]
            assert "Hello from session one." in contents
            assert "Hello from session two." not in contents

    def test_switch_session_leaves_an_open_plan(self, tmp_path):
        """Plan mode is session-scoped too: switching must not carry a
        plan into the other session."""
        llm = make_mock_llm(propose_plan_response(_plan()))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            resp = client.post("/api/sessions", json={"title": "other"})
            assert resp.status_code == 201
            session_b = resp.json()["id"]

            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            _wait_for(ws, "agent_finished")

            ws.send_json({"cmd": "switch_session", "session_id": session_b})
            _wait_for(ws, "ack")
            replay = _wait_for(ws, "hello")
            assert replay["session"]["id"] == session_b
            assert replay["session"]["mode_label"] == "MANUAL"
            assert replay["session"]["gating_editable"] is True
            mgr = client.app.state.web.session_mgr
            assert (
                mgr.agent_mode is AgentMode.EXECUTE
            )

    def test_switch_session_unknown_session(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "switch_session", "session_id": "nope"})
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["code"] == "not_found"
            assert "nope" in error["message"]

    def test_new_conversation_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "new_conversation"})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "busy",
                "message": "A turn is already running.",
            }
            # Clean up so the runner isn't left paused.
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_switch_session_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "switch_session", "session_id": "whatever"})
            error = ws.receive_json()
            assert error["code"] == "busy"
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_new_conversation_holds_lock_against_starting_turn(self, tmp_path):
        """TOCTOU regression: new_conversation's busy check and the
        mutation are atomic — a turn arriving mid-mutation (another tab)
        is rejected, never started behind a hello replay wipe."""
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            state = client.app.state.web
            probe: dict = {}
            original_new_conversation = state.session_mgr.new_conversation

            async def new_conversation_with_sneak_attempt(title=None):
                probe["lock_held"] = state.runner.busy
                probe["sneak_accepted"] = await state.runner.start("sneak")
                return await original_new_conversation(title=title)

            state.session_mgr.new_conversation = new_conversation_with_sneak_attempt
            ws.send_json({"cmd": "new_conversation"})
            ack = _wait_for(ws, "ack")
            assert ack["accepted"] is True
            replay = _wait_for(ws, "hello")
            assert replay["conversation"]["sequence_num"] == 2

            assert probe["lock_held"] is True
            assert probe["sneak_accepted"] is False
            assert llm.call_count == 1  # only the real "hi" turn
            assert state.runner.busy is False

    def test_rename_conversation_acks_and_broadcasts_session_info(self, tmp_path):
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "hi"})
                _wait_for(ws, "agent_finished")

                mgr = client.app.state.web.session_mgr
                conv_id = mgr.conversation.id
                ws.send_json({
                    "cmd": "rename_conversation",
                    "title": "  Release the kraken  ",
                })
                ack = _wait_for(ws, "ack")
                assert ack == {
                    "type": "ack",
                    "cmd": "rename_conversation",
                    "accepted": True,
                }
                # Every tab relabels its header off the broadcast — a hello
                # replay would wipe the console scroll-back instead.
                info = _wait_for(ws, "session_info")
                assert info["conversation"]["title"] == "Release the kraken"

                # Metadata only: the same conversation stays active, in
                # place, with its transcript — nothing is archived the way
                # new_conversation would archive it.
                assert mgr.conversation.id == conv_id
                assert [m.content for m in mgr.context.messages[-2:]] == [
                    "hi",
                    "Hello.",
                ]

            # Persisted, not just in memory: a reload replays the new title.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                assert hello["conversation"]["title"] == "Release the kraken"
                contents = [m["content"] for m in hello["messages"]]
                assert "hi" in contents

    def test_rename_conversation_rejects_an_empty_title(self, tmp_path):
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            for bad in ("", "   ", None, 7):
                ws.send_json({"cmd": "rename_conversation", "title": bad})
                error = _wait_for(ws, "error")
                assert error == {
                    "type": "error",
                    "code": "invalid_title",
                    "message": "A conversation title cannot be empty.",
                }
            # Refused, not applied — the auto-title still stands.
            assert client.app.state.web.session_mgr.conversation.title == "hi"

    def test_rename_conversation_clamps_to_the_title_limit(self, tmp_path):
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "rename_conversation", "title": "t" * 200})
            _wait_for(ws, "ack")
            info = _wait_for(ws, "session_info")
            # The same clamp the auto-title applies to a first user input.
            assert info["conversation"]["title"] == "t" * MAX_TITLE_LENGTH

    def test_rename_conversation_lands_while_a_turn_runs(self, tmp_path):
        """A rename is metadata, so it takes no busy lock: a tab can fix a
        bad auto-title while the turn that produced it is still running."""
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "rename_conversation", "title": "mid-turn"})
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack",
                "cmd": "rename_conversation",
                "accepted": True,
            }
            info = _wait_for(ws, "session_info")
            assert info["conversation"]["title"] == "mid-turn"

            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_a_generated_title_relabels_open_tabs(self, tmp_path):
        """The endpoint's title replaces the seed mid-turn, pushed as the
        same session_info frame a rename rides."""
        llm = make_mock_llm(
            text_response("Hello.", title="Generated title"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            frames = _collect_until(ws, "agent_finished")

            # The seed is broadcast at classification; the generated title
            # replaces it while the first response is still completing.
            titles = [
                frame["conversation"]["title"] for frame in frames
                if frame["type"] == "session_info"
            ]
            assert titles == ["hi", "Generated title"]
            mgr = client.app.state.web.session_mgr
            assert mgr.conversation.title == "Generated title"


# ============================================================================
# Slash commands (dispatch locally, never to the LLM)
# ============================================================================


class TestSlashCommands:
    def test_help_broadcasts_help_text(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/help"})
            notice = _wait_for(ws, "notice")
            assert "Slash Commands" in notice["message"]
            assert "/mode" in notice["message"]
            assert llm.call_count == 0

    def test_mode_shows_status_notice(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/mode"})
            notice = _wait_for(ws, "notice")
            assert "Mode:" in notice["message"]
            assert llm.call_count == 0

    def test_mode_auto_broadcasts_session_info_and_notice(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/mode auto"})
            # A session_info frame (header update), not a full hello
            # replay — the console scroll-back must survive.
            frame = ws.receive_json()
            assert frame["type"] == "session_info"
            assert frame["session"]["permission_mode"] == "auto"
            notice = _wait_for(ws, "notice")
            assert "**Gating:** AUTO" in notice["message"]
            assert client.app.state.web.session_mgr.permission_mode.value == "auto"

    def test_mode_auto_leaves_an_open_plan(self, tmp_path):
        """A plan left open by a rejected proposal is ended by
        ``/mode auto`` — the explicit exit, as in the CLI."""
        llm = make_mock_llm(propose_plan_response(_plan()))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")
            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            _wait_for(ws, "agent_finished")

            ws.send_json({"cmd": "turn", "input": "/mode auto"})
            info = None
            for _ in range(20):
                frame = ws.receive_json()
                if (
                    frame["type"] == "session_info"
                    and frame["session"]["permission_mode"] == "auto"
                ):
                    info = frame
                    break
            assert info is not None
            mgr = client.app.state.web.session_mgr
            assert (
                mgr.agent_mode is AgentMode.EXECUTE
            )
            assert mgr.permission_mode.value == "auto"

    def test_mode_does_not_clear_previous_notices(self, tmp_path):
        """Regression: /help then /mode must not wipe the console.

        The mutating broadcast used to be a full hello replay, which
        resets all blocks — the /help output vanished with no
        scroll-back.  Bare /mode changes nothing, so the notice is the
        only frame: no hello, no session_info.
        """
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/help"})
            _wait_for(ws, "notice")

            ws.send_json({"cmd": "turn", "input": "/mode"})
            frame = ws.receive_json()
            assert frame["type"] == "notice"  # straight to the notice
            assert "Mode:" in frame["message"]
            assert llm.call_count == 0

    def test_clear_archives_and_broadcasts_hello(self, tmp_path):
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            ws.send_json({"cmd": "turn", "input": "/clear"})
            replay = _wait_for(ws, "hello")
            assert replay["conversation"]["sequence_num"] == 2
            assert replay["messages"] == []
            notice = _wait_for(ws, "notice")
            assert "Started new conversation" in notice["message"]
            assert llm.call_count == 1  # only the real turn hit the LLM

    def test_quit_and_view_unavailable(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/quit"})
            notice = _wait_for(ws, "notice")
            assert "not available in the web UI" in notice["message"]

            ws.send_json({"cmd": "turn", "input": "/view 1"})
            notice = _wait_for(ws, "notice")
            assert "not available in the web UI" in notice["message"]

            # The connection is still alive after both.
            ws.send_json({"cmd": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            assert llm.call_count == 0

    def test_unknown_slash_command_notice(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/nope"})
            notice = _wait_for(ws, "notice")
            assert "Unknown command: /nope" in notice["message"]
            assert llm.call_count == 0

    def test_mutating_slash_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "turn", "input": "/clear"})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "busy",
                "message": "A turn is already running.",
            }
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_help_allowed_while_busy(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "turn", "input": "/help"})
            notice = _wait_for(ws, "notice")
            assert "Slash Commands" in notice["message"]
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_failed_resume_does_not_replay_hello(self, tmp_path):
        """Regression: a failed /resume (bad id) changes nothing — no
        hello replay, so the console scroll-back (/help output) survives,
        and the current conversation stays active.

        The replay decision used to be made on the command string, so a
        failed resume broadcast a full hello that reset all blocks.
        """
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            ws.send_json({"cmd": "turn", "input": "/help"})
            _wait_for(ws, "notice")

            conv_id = client.app.state.web.session_mgr.conversation.id
            ws.send_json({"cmd": "turn", "input": "/resume no-such-id"})
            frame = ws.receive_json()
            assert frame["type"] == "notice"  # no hello replay first
            assert "not found" in frame["message"]

            # The failed resume is a no-op: same conversation, still active.
            mgr = client.app.state.web.session_mgr
            assert mgr.conversation.id == conv_id
            assert mgr.conversation.status == "active"
            assert llm.call_count == 1

    def test_unknown_prefix_is_not_a_mode_change(self, tmp_path):
        """Regression: /moded (a prefix of /mode) is an unknown command,
        not a mutation — it must not broadcast session_info or wipe the
        console.
        """
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/moded"})
            frame = ws.receive_json()
            assert frame["type"] == "notice"  # straight to the notice
            assert "Unknown command: /moded" in frame["message"]
            assert llm.call_count == 0

    def test_unknown_prefix_not_busy_gated(self, tmp_path):
        """Regression: the busy gate matches exact commands — /moded while
        a turn runs is an informational notice, not a busy rejection."""
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "turn", "input": "/moded"})
            notice = _wait_for(ws, "notice")
            assert "Unknown command: /moded" in notice["message"]
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_mutation_holds_lock_against_starting_turn(self, tmp_path):
        """TOCTOU regression: the busy check and the mutation are atomic.

        A turn arriving while /clear is mid-dispatch (another tab) used
        to slip in between the ``busy`` check and the mutation — the
        sneaked turn started, and the hello replay then wiped its
        transcript mid-run.  The mutation must hold the busy lock, so
        the sneaked start is rejected and the LLM is never hit twice.
        """
        llm = make_mock_llm(text_response("Hello."))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "hi"})
            _wait_for(ws, "agent_finished")

            state = client.app.state.web
            probe: dict = {}
            original_dispatch = state.cmd_dispatcher.dispatch

            async def dispatch_with_sneak_attempt(text: str) -> CommandResult:
                # The mutation is under way — the lock is already held,
                # so the simulated second tab's turn must be rejected.
                probe["lock_held"] = state.runner.busy
                probe["sneak_accepted"] = await state.runner.start("sneak")
                return await original_dispatch(text)

            state.cmd_dispatcher.dispatch = dispatch_with_sneak_attempt
            ws.send_json({"cmd": "turn", "input": "/clear"})
            replay = _wait_for(ws, "hello")
            assert replay["conversation"]["sequence_num"] == 2

            assert probe["lock_held"] is True
            assert probe["sneak_accepted"] is False
            assert llm.call_count == 1  # only the real "hi" turn
            assert state.runner.busy is False


# ============================================================================
# Simple commands
# ============================================================================


class TestSimpleCommands:
    def test_ping_pong(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "ping"})
            assert ws.receive_json() == {"type": "pong"}

    def test_set_mode(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_mode", "mode": "auto"})
            ack = ws.receive_json()
            assert ack == {"type": "ack", "cmd": "set_mode", "accepted": True}
            assert client.app.state.web.session_mgr.permission_mode.value == "auto"

    def test_set_mode_plan(self, tmp_path):
        """The pill's plan state flags the next turn for plan mode (same
        semantics as ``/mode plan``) and broadcasts session_info so every
        tab's pill updates."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_mode", "mode": "plan"})
            ack = ws.receive_json()
            assert ack == {"type": "ack", "cmd": "set_mode", "accepted": True}
            mgr = client.app.state.web.session_mgr
            assert mgr.permission_mode.value == "manual"
            assert mgr.agent_mode is AgentMode.PLAN
            info = ws.receive_json()
            assert info["type"] == "session_info"
            assert info["session"]["mode_label"] == "PLAN"

    def test_set_mode_manual_clears_plan(self, tmp_path):
        """Switching back to manual/auto cancels a pending plan flag,
        mirroring the CLI's ``/mode manual``."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_mode", "mode": "plan"})
            ws.receive_json()  # ack
            ws.receive_json()  # session_info
            ws.send_json({"cmd": "set_mode", "mode": "manual"})
            # The gating flip is pushed by the observer before the ack —
            # drain either way.
            ack = _wait_for(ws, "ack")
            assert ack == {
                "type": "ack", "cmd": "set_mode", "accepted": True,
            }
            info = _wait_for(ws, "session_info")
            assert info["session"]["mode_label"] == "MANUAL"
            mgr = client.app.state.web.session_mgr
            assert mgr.permission_mode.value == "manual"
            assert (
                mgr.agent_mode is AgentMode.EXECUTE
            )

    def test_set_mode_invalid(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_mode", "mode": "sneaky"})
            error = ws.receive_json()
            assert error["code"] == "invalid_mode"

    def test_set_mode_non_string_rejected(self, tmp_path):
        """A non-string mode (JSON array/object) must not raise a
        TypeError that kills the connection — same invalid_mode error."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_mode", "mode": ["auto"]})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "invalid_mode",
                "message": "mode must be 'manual', 'auto' or 'plan'.",
            }
            # The connection survives.
            ws.send_json({"cmd": "ping"})
            assert ws.receive_json() == {"type": "pong"}

    def test_set_mode_plan_while_busy_rejected(self, tmp_path):
        """Plan flags the next turn, so it can only be set while idle —
        a mid-turn click is rejected with a busy error and leaves the
        pending flag untouched."""
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "set_mode", "mode": "plan"})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "busy",
                "message": "Plan mode can only be set while the agent is idle.",
            }
            mgr = client.app.state.web.session_mgr
            assert (
                mgr.agent_mode is AgentMode.EXECUTE
            )
            assert mgr.permission_mode.value == "manual"

            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_set_mode_gating_frozen_until_plan_approved(self, tmp_path):
        """Gating is pinned to manual while a plan awaits approval — a
        flip is rejected with a frozen error, whichever tab clicks."""
        llm = make_mock_llm(
            propose_plan_response(_plan()),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "turn",
                "input": "refactor thing",
                "force_plan": True,
            })
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "set_mode", "mode": "auto"})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "frozen",
                "message": "Gating is fixed to manual until the plan is approved.",
            }
            mgr = client.app.state.web.session_mgr
            assert mgr.permission_mode.value == "manual"

            ws.send_json({
                "cmd": "answer_tool",
                "tool_id": "plan-1",
                "answers": [{"choice": 2}],
            })
            _wait_for(ws, "agent_finished")

    def test_set_mode_gating_allowed_during_executing(self, tmp_path):
        """A live gating flip while a plain turn runs (EXECUTE) is
        allowed and takes effect immediately."""
        llm = make_mock_llm(
            pause_on_write(str(tmp_path / "out.txt")),
            text_response("Done."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "set_mode", "mode": "auto"})
            ack = ws.receive_json()
            assert ack == {"type": "ack", "cmd": "set_mode", "accepted": True}
            mgr = client.app.state.web.session_mgr
            assert mgr.permission_mode.value == "auto"
            info = ws.receive_json()
            assert info["type"] == "session_info"
            assert info["session"]["gating_editable"] is True
            assert info["session"]["permission_mode"] == "auto"

            # The parked approval is still answerable.
            ws.send_json({
                "cmd": "answer_tool", "tool_id": "call_write",
                "answers": [{"choice": 0}],
            })
            _wait_for(ws, "ack")
            _wait_for(ws, "agent_finished")

    def test_set_mode_gating_allowed_during_execution(self, tmp_path):
        """Once the plan is approved (the turn mode is EXECUTE),
        gating flips are live again — e.g. downgrading back to
        manual mid-execution."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            sm = client.app.state.web.session_mgr.state_machine
            # Each transition broadcasts a session_info now — drain them
            # before asserting the ack's frame order.
            assert sm.transition(SessionMode.RUNNING)
            assert sm.transition(SessionMode.FINISHED)
            for _ in range(2):
                assert ws.receive_json()["type"] == "session_info"

            ws.send_json({"cmd": "set_mode", "mode": "auto"})
            ack = _wait_for(ws, "ack")
            assert ack == {"type": "ack", "cmd": "set_mode", "accepted": True}
            assert client.app.state.web.session_mgr.permission_mode.value == "auto"
            info = _wait_for(ws, "session_info")
            assert info["session"]["gating_editable"] is True
            assert info["session"]["permission_mode"] == "auto"
            # Execution is an ordinary turn, so the pill reads the gate.
            assert info["session"]["mode_label"] == "AUTO"

    def test_unknown_command(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "do_the_thing"})
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["code"] == "unknown_command"

    def test_turn_without_input(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn"})
            error = ws.receive_json()
            assert error["code"] == "invalid_input"


# ============================================================================
# Reasoning (thinking mode)
# ============================================================================


class TestReasoningTurn:
    """A thinking-mode turn drives the real pipeline: chunked reasoning
    frames, the usage split, the replayed card, and the echo the API
    demands between tool rounds."""

    def test_reasoning_frames_stream_before_the_answer(self, tmp_path):
        llm = make_mock_llm(
            reasoning_response("weigh options carefully", "the answer"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "think it through"})

            fragments: list[str] = []
            content = ""
            finished: dict = {}
            while not finished:
                frame = ws.receive_json()
                if frame["type"] == "reasoning_delta":
                    fragments.append(frame["text_delta"])
                elif frame["type"] == "content_delta":
                    # Reasoning always precedes its answer.
                    assert fragments, "content arrived before any reasoning"
                    content += frame["text_delta"]
                elif frame["type"] == "agent_finished":
                    finished = frame

            # The mock chunks the reasoning, so more than one frame arrives
            # and the fragments accumulate to the whole thought.
            assert len(fragments) > 1
            assert "".join(fragments) == "weigh options carefully"
            assert content == "the answer"
            assert finished["usage"]["reasoning_tokens"] == 40

    def test_hello_replays_the_thinking_card(self, tmp_path):
        llm = make_mock_llm(
            reasoning_response("weigh options", "the answer"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()  # hello
                ws.send_json({"cmd": "turn", "input": "hi"})
                _wait_for(ws, "agent_finished")

            # Reconnect — the assistant entry carries the reasoning so the
            # card replays above the bubble, as it streamed.
            with client.websocket_connect("/ws") as ws:
                hello = ws.receive_json()
                assert hello["messages"] == [
                    {"role": "user", "content": "hi"},
                    {
                        "role": "assistant",
                        "content": "the answer",
                        "reasoning": "weigh options",
                    },
                ]

    def test_tool_round_echoes_reasoning_into_the_next_call(self, tmp_path):
        """DeepSeek rejects a tool-round request whose assistant message
        dropped its reasoning — the second call's history must still carry
        the block."""
        target = tmp_path / "note.txt"
        target.write_text("hello\n", encoding="utf-8")
        llm = make_mock_llm(
            LLMResponse(
                messages=[Message.assistant([
                    MessageBlock.reasoning_block("I need the file first."),
                    MessageBlock.tool_use_block(
                        "call_read", "read_file",
                        {"file_path": str(target)},
                    ),
                ])],
                stop_reason="tool_use",
                usage=TokenUsage(
                    input_tokens=10, output_tokens=20, reasoning_tokens=12,
                ),
            ),
            text_response("read it"),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "read the file"})
            _wait_for(ws, "agent_finished")

        assert len(llm.messages_history) == 2
        second_call = llm.messages_history[1]
        assistants = [m for m in second_call if m.role == "assistant"]
        assert any(
            m.reasoning == "I need the file first." for m in assistants
        )
        assert any(
            b.type == "tool_use" and b.tool_id == "call_read"
            for m in assistants for b in m.blocks
        )


# ============================================================================
# Model selection commands
# ============================================================================


class TestModelSelectionCommands:
    """/model and /effort over the browser.

    The input bar sends any slash command, so both arrive here for free —
    what they need is classification as session mutations, which is what
    makes them busy-gated and gives them a session_info broadcast.
    """

    def test_model_shows_the_current_selection(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/model"})
            notice = _wait_for(ws, "notice")
            assert "**Model:** test-model" in notice["message"]
            assert "**Slots:**" in notice["message"]
            assert llm.call_count == 0

    def test_model_switch_broadcasts_session_info(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/model flash"})
            # A session_info frame (header update), not a hello replay.
            frame = ws.receive_json()
            assert frame["type"] == "session_info"
            assert frame["session"]["model"] == "deepseek-flash"
            notice = _wait_for(ws, "notice")
            assert "**Model:** deepseek-flash" in notice["message"]
            assert client.app.state.web.session_mgr.model == "deepseek-flash"

    def test_unknown_slot_is_a_notice_not_a_switch(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/model gpt-4o"})
            notice = _wait_for(ws, "notice")
            assert "unknown model slot" in notice["message"]
            assert client.app.state.web.session_mgr.model == "test-model"

    def test_effort_switch_broadcasts_session_info(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "/effort low"})
            frame = ws.receive_json()
            assert frame["type"] == "session_info"
            notice = _wait_for(ws, "notice")
            assert "**Effort:** low" in notice["message"]
            assert "**Output budget:** 32,768" in notice["message"]
            assert client.app.state.web.session_mgr.effort == "low"

    def test_model_switch_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "turn", "input": "/model flash"})
            error = ws.receive_json()
            assert error == {
                "type": "error",
                "code": "busy",
                "message": "A turn is already running.",
            }
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")


# ============================================================================
# Model selection on the session frames
# ============================================================================


class TestModelSelectionPayload:
    """The selection as the input bar's pill reads it.

    ``model`` alone cannot drive a picker: it is the resolved spec, so the
    slots it could be switched to — and the effort tier the conversation
    runs with — have to ride the same payload.
    """

    def test_hello_carries_effort_and_the_slots(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            session = ws.receive_json()["session"]
            # The fixture's settings: default and flash ship the same id,
            # pro is retargeted, so "which slot is live" is answerable here
            # by spec matching alone.
            assert session["effort"] == "high"
            assert session["model_slots"] == [
                {
                    "name": "default",
                    "spec": "deepseek-flash",
                    "context_tokens": 200_000,
                },
                {"name": "pro", "spec": "test-model", "context_tokens": 200_000},
                {
                    "name": "flash",
                    "spec": "deepseek-flash",
                    "context_tokens": 200_000,
                },
            ]

    def test_a_suffix_names_its_slots_window(self, tmp_path):
        """The window is computed server-side — ``[1m]`` is Toddler's own
        notation, so the frontend cannot derive it from the spec."""
        app = _app(tmp_path, make_mock_llm(), model_pro="test-model[1m]")
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            session = ws.receive_json()["session"]
            windows = {
                slot["name"]: slot["context_tokens"]
                for slot in session["model_slots"]
            }
            assert windows == {"default": 200_000, "pro": 1_000_000, "flash": 200_000}
            # The spec keeps the notation; the pill shows it verbatim.
            assert session["model"] == "test-model[1m]"

    def test_a_switch_is_reflected_on_the_next_frame(self, tmp_path):
        """The payload is read from the manager, never captured at startup,
        so the frame that follows a switch carries the new pair."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_model", "slot": "flash"})
            frame = _wait_for(ws, "session_info")
            assert frame["session"]["model"] == "deepseek-flash"
            assert frame["session"]["effort"] == "high"

    def test_the_slot_travels_with_the_spec(self, tmp_path):
        """`model` alone cannot say which row a picker should highlight:
        the fixture's `default` and `flash` both name `deepseek-flash`, so
        the slot name is what tells them apart."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["session"]["model_slot"] == "pro"

            ws.send_json({"cmd": "set_model", "slot": "flash"})
            frame = _wait_for(ws, "session_info")
            # The spec moved off pro; the slot names the row that was picked.
            assert frame["session"]["model"] == "deepseek-flash"
            assert frame["session"]["model_slot"] == "flash"

            # A pick between two slots naming the SAME model still moves it —
            # this is the case the spec cannot express.
            ws.send_json({"cmd": "set_model", "slot": "default"})
            frame = _wait_for(ws, "session_info")
            assert frame["session"]["model"] == "deepseek-flash"
            assert frame["session"]["model_slot"] == "default"


# ============================================================================
# Model selection commands (the input bar's pill)
# ============================================================================


class TestModelEffortCommands:
    """``set_model`` / ``set_effort`` — what the pill's rows send.

    The slash commands reach the same manager methods, but answer with a
    notice; these ack and broadcast ``session_info``, so a pill click
    updates every tab without writing a line into the console.
    """

    def test_set_model_acks_and_broadcasts(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_model", "slot": "flash"})
            ack = _wait_for(ws, "ack")
            assert ack == {"type": "ack", "cmd": "set_model", "accepted": True}
            frame = _wait_for(ws, "session_info")
            assert frame["session"]["model"] == "deepseek-flash"
            assert client.app.state.web.session_mgr.model == "deepseek-flash"
            # A selection is not a turn — the model is never asked anything.
            assert llm.call_count == 0

    def test_the_slot_is_normalized_like_the_cli(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_model", "slot": "  PRO  "})
            assert _wait_for(ws, "ack")["accepted"] is True
            assert client.app.state.web.session_mgr.model == "test-model"

    def test_unknown_slot_is_an_error_not_a_switch(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_model", "slot": "gpt-4o"})
            error = _wait_for(ws, "error")
            assert error["code"] == "invalid_slot"
            assert "default, pro, flash" in error["message"]
            assert client.app.state.web.session_mgr.model == "test-model"

    def test_a_non_string_slot_is_rejected(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_model", "slot": 3})
            assert _wait_for(ws, "error")["code"] == "invalid_slot"

    def test_set_effort_acks_and_broadcasts(self, tmp_path):
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_effort", "tier": "low"})
            ack = _wait_for(ws, "ack")
            assert ack == {"type": "ack", "cmd": "set_effort", "accepted": True}
            frame = _wait_for(ws, "session_info")
            assert frame["session"]["effort"] == "low"
            # The model is untouched — the two switches are independent.
            assert frame["session"]["model"] == "test-model"
            assert client.app.state.web.session_mgr.effort == "low"

    def test_unknown_tier_is_an_error_not_a_switch(self, tmp_path):
        """The endpoint coerces an unknown tier to ``max``, so a typo has
        to fail here rather than silently spend the top budget."""
        llm = make_mock_llm()
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "set_effort", "tier": "ludicrous"})
            error = _wait_for(ws, "error")
            assert error["code"] == "invalid_effort"
            assert client.app.state.web.session_mgr.effort == "high"

    def test_set_model_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "set_model", "slot": "flash"})
            assert _wait_for(ws, "error")["code"] == "busy"
            assert client.app.state.web.session_mgr.model == "test-model"
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

    def test_set_effort_while_busy_rejected(self, tmp_path):
        llm = make_mock_llm(pause_on_write(str(tmp_path / "out.txt")))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "write"})
            _wait_for(ws, "agent_paused")

            ws.send_json({"cmd": "set_effort", "tier": "none"})
            assert _wait_for(ws, "error")["code"] == "busy"
            assert client.app.state.web.session_mgr.effort == "high"
            ws.send_json({"cmd": "cancel"})
            _wait_for(ws, "turn_cancelled")

# ============================================================================
# Background tool calls
# ============================================================================


class TestBackgroundTool:
    """The background_tool command detaches a running call."""

    def test_background_tool_when_idle_returns_false(self, tmp_path):
        llm = make_mock_llm(text_response("Hi"))
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({
                "cmd": "background_tool", "tool_id": "missing",
            })
            ack = ws.receive_json()
            assert ack == {
                "type": "ack",
                "cmd": "background_tool",
                "accepted": False,
            }

    def test_background_tool_detaches_and_loop_continues(self, tmp_path):
        llm = make_mock_llm(
            LLMResponse(
                messages=[Message.assistant([
                    MessageBlock.tool_use_block(
                        "c1", "shell",
                        {
                            "command": "sleep 0.5",
                            "working_dir": str(tmp_path),
                            "description": "wait",
                        },
                    ),
                    MessageBlock.tool_use_block(
                        "c2", "shell",
                        {
                            "command": "echo second",
                            "working_dir": str(tmp_path),
                            "description": "echo",
                        },
                    ),
                ])],
                stop_reason="tool_use",
                usage=TokenUsage(input_tokens=10, output_tokens=5),
            ),
            text_response("Done."),
        )
        app = _app(tmp_path, llm)
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.receive_json()  # hello
            ws.send_json({"cmd": "turn", "input": "run both"})

            start = _wait_for(ws, "tool_call_start")
            assert start["tool_id"] == "c1"
            assert start["backgroundable"] is True
            _wait_for(ws, "agent_paused")

            ws.send_json({
                "cmd": "answer_tool", "tool_id": "c1",
                "answers": [{"choice": 0}],
            })
            ws.send_json({
                "cmd": "background_tool", "tool_id": "c1",
            })

            frames = _collect_until(ws, "agent_finished", max_frames=100)
            acks = [
                f for f in frames
                if f["type"] == "ack" and f["cmd"] == "background_tool"
            ]
            assert acks and acks[0]["accepted"] is True
            backgrounded = [
                f for f in frames if f["type"] == "tool_backgrounded"
            ]
            assert len(backgrounded) == 1
            assert backgrounded[0]["tool_id"] == "c1"
            ends = [
                f for f in frames if f["type"] == "tool_call_end"
            ]
            assert [f["tool_id"] for f in ends] == ["c2", "c1"]
            assert all(f["result"]["success"] for f in ends)
            assert ends[0]["result"]["output"].strip() == "second"
            # The backgrounded call's end lands after the next call's.
            types = [f["type"] for f in frames]
            assert types.index("tool_backgrounded") < types.index(
                "tool_call_end",
            )

"""The dummy provider dispatches on the user's own text.

A request-only ``<system-reminder>`` rides the last user message, so the
``TEST=cli`` dummy must strip it before its exact-equality dispatch —
otherwise ``"plan"`` and ``"plan mode"`` no longer select their canned
flows.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from toddler.llm._async_openai import _strip_reminder

_REPO_ROOT = Path(__file__).resolve().parents[1]

#: Dispatch the canned chunks for one user input, with a reminder
#: appended exactly as the loop appends it, and print the tool names the
#: response calls.
_SCRIPT = """\
import json
import sys

from toddler.llm._async_openai import _DummyStream

content = sys.argv[1] + "\\n\\n<system-reminder>\\nCurrent mode: PLAN\\n</system-reminder>"
stream = _DummyStream([{"role": "user", "content": content}])
names = []
for chunk in stream._build_chunks():
    calls = getattr(chunk.choices[0].delta, "tool_calls", None) or []
    for call in calls:
        if call.function.name:
            names.append(call.function.name)
print(json.dumps(names))
"""


def _dispatch_with_reminder(user_input: str) -> list[str]:
    """Run the dummy in a subprocess with ``TEST=cli`` set at import."""
    env = {**os.environ, "TEST": "cli"}
    completed = subprocess.run(
        [sys.executable, "-c", _SCRIPT, user_input],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout)


def test_strip_reminder_restores_the_user_content():
    assert _strip_reminder(
        "plan\n\n<system-reminder>\nCurrent mode: PLAN\n</system-reminder>"
    ) == "plan"
    assert _strip_reminder(
        "plan mode\n\n<system-reminder>\nCurrent mode: EXECUTE\n"
        "</system-reminder>"
    ) == "plan mode"


def test_strip_reminder_leaves_plain_content_alone():
    assert _strip_reminder("plain") == "plain"
    assert _strip_reminder("") == ""


def test_plan_still_selects_the_proposal():
    assert _dispatch_with_reminder("plan") == ["propose_plan"]


def test_plan_mode_still_selects_the_entry():
    assert _dispatch_with_reminder("plan mode") == ["enter_plan_mode"]


def test_an_ordinary_input_still_falls_through_to_unknown():
    """The reminder never makes an input look like a keyword."""
    assert _dispatch_with_reminder("read") == ["read_file"]


_RESPONSE_SCRIPT = """\
import json
import sys

from toddler.llm._async_openai import _DummyStream

response = _DummyStream.response([{"role": "user", "content": sys.argv[1]}])
calls = response.choices[0].message.tool_calls or []
print(json.dumps([
    {
        "id": call.id,
        "name": call.function.name,
        "arguments": json.loads(call.function.arguments),
    }
    for call in calls
]))
"""


def _folded_response(user_input: str) -> list[dict]:
    """Fold the dummy's chunks into the non-streaming response shape."""
    env = {**os.environ, "TEST": "cli"}
    completed = subprocess.run(
        [sys.executable, "-c", _RESPONSE_SCRIPT, user_input],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout)


def test_shell2_returns_two_shell_calls_that_sleep_over_five_seconds():
    assert _dispatch_with_reminder("shell2") == ["shell", "shell"]
    calls = _folded_response("shell2")
    assert [call["name"] for call in calls] == ["shell", "shell"]
    assert len({call["id"] for call in calls}) == 2
    assert [call["arguments"]["command"] for call in calls] == [
        'sleep 6; echo "slept 6 seconds"',
        'sleep 7; echo "slept 7 seconds"',
    ]

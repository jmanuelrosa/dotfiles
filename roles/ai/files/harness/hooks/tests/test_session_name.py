"""`session-name.sh` promotes Claude's generated title to the session name, and only once.

The failure that matters is overwriting a name the user chose, so that case is asserted
beside the promotion itself. Everything else must stay silent, because a prompt hook's plain
stdout is added to the model's context.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "session-name.sh"


@pytest.fixture
def name(tmp_path):
    """name(entries, **payload) -> the sessionTitle the hook set, or None when it was silent."""

    def run(entries, **payload):
        transcript = tmp_path / "session.jsonl"
        transcript.write_text("".join(f"{json.dumps(entry)}\n" for entry in entries))
        return submit({"transcript_path": str(transcript), **payload})

    return run


def submit(payload):
    done = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0, done.stderr
    if not done.stdout:
        return None
    output = json.loads(done.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "UserPromptSubmit"
    return output["sessionTitle"]


def title(text):
    return {"type": "ai-title", "aiTitle": text}


def test_the_generated_title_becomes_the_name(name):
    assert name([{"type": "user"}, title("Fix login redirect"), {"type": "assistant"}]) == "Fix login redirect"


def test_the_newest_title_wins(name):
    assert name([title("First"), title("From the plan")]) == "From the plan"


def test_a_name_the_user_chose_is_kept(name):
    assert name([title("Generated")], session_title="mine") is None


def test_the_first_prompt_has_no_title_yet(name):
    assert name([{"type": "user"}]) is None


def test_a_title_quoted_in_a_message_is_not_a_title(name):
    assert name([{"type": "user", "message": title("Quoted")}]) is None


@pytest.mark.parametrize("payload", [{}, [], {"transcript_path": "/nonexistent.jsonl"}, {"transcript_path": None}])
def test_an_unusable_payload_is_silent(payload):
    assert submit(payload) is None

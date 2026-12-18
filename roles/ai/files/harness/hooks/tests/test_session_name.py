"""session-name.sh names an unnamed Claude session after its first prompt, once the first turn completes.

The title call is a forked `claude -p`, so the parent is tested for what it decides to start and
the child is run directly against a fake `claude` on PATH. Every test points the cache at tmp_path.
"""

import importlib.machinery
import importlib.util
import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "session-name.sh"
loader = importlib.machinery.SourceFileLoader("session_name", str(HOOK))
spec = importlib.util.spec_from_loader("session_name", loader)
hook = importlib.util.module_from_spec(spec)
loader.exec_module(hook)

SESSION = "a8cd374d-af95-4652-b099-9243e28c7519"


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


@pytest.fixture
def transcript(tmp_path):
    path = tmp_path / "session.jsonl"

    def write(*entries):
        path.write_text("".join(f"{json.dumps(entry)}\n" for entry in entries))
        return str(path)

    return write


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(hook, "ATTEMPTS", tmp_path / "cache" / "claude-session-title")
    return hook.ATTEMPTS


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """fake_claude(stdout, code) puts a `claude` on PATH that prints stdout and exits with code."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    def install(stdout, code=0):
        script = bin_dir / "claude"
        script.write_text(f"#!/bin/sh\nprintf '%s' {shlex.quote(stdout)}\nexit {code}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    return install


def named_by_the_child(session, transcript_path, prompt):
    done = subprocess.run(
        [sys.executable, str(HOOK), "--generate", session, transcript_path],
        input=prompt, capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0, done.stderr


def test_the_cleaned_title_is_recorded_the_way_rename_records_it(transcript, fake_claude, cache):
    path = transcript(user("why does the login page loop?"), assistant("Checking"))
    fake_claude('"Fix the login: redirect!"\n')
    named_by_the_child(SESSION, path, "why does the login page loop?")
    with open(path, encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh][-2:]
    assert records == [
        {"type": "custom-title", "customTitle": "Fix the login redirect", "sessionId": SESSION},
        {"type": "agent-name", "agentName": "Fix the login redirect", "sessionId": SESSION},
    ]


def test_clean_title_strips_escapes_and_punctuation():
    assert hook.clean_title("\x1b[31m\"Fix\tlogin: redirect!\"\x1b[0m\n") == "Fix login redirect"


def test_the_first_real_prompt_is_taken_not_a_command(transcript):
    path = transcript(user("<command-name>/clear</command-name>"), user("Fix the login redirect"), assistant("ok"))
    assert hook.scan(path) == ("Fix the login redirect", False)


def test_a_session_with_a_name_is_not_named_again(transcript, cache):
    path = transcript(user("hello"), {"type": "custom-title", "customTitle": "mine", "sessionId": SESSION})
    assert hook.scan(path) == ("hello", True)


def test_the_child_keeps_a_name_given_while_the_request_was_out(transcript, fake_claude, cache):
    path = transcript(user("hello"))
    fake_claude("Greeting")
    before = Path(path).read_text()
    Path(path).write_text(before + json.dumps({"type": "custom-title", "customTitle": "mine", "sessionId": SESSION}) + "\n")
    named_by_the_child(SESSION, path, "hello")
    assert "Greeting" not in Path(path).read_text()


def test_a_failed_title_call_records_nothing(transcript, fake_claude, cache):
    path = transcript(user("hello"))
    fake_claude("", code=1)
    named_by_the_child(SESSION, path, "hello")
    assert "custom-title" not in Path(path).read_text()


def test_the_first_completed_turn_forks_one_child_and_leaves_a_marker(transcript, cache, monkeypatch):
    forks = []

    class FakeChild:
        stdin = type("Pipe", (), {"write": lambda self, data: forks.append(data), "close": lambda self: None})()

    monkeypatch.setattr(hook.subprocess, "Popen", lambda argv, **kwargs: forks.append(argv) or FakeChild())
    path = transcript(user("why does the login page loop?"), assistant("Checking"))
    hook.start({"session_id": SESSION, "transcript_path": path})
    hook.start({"session_id": SESSION, "transcript_path": path})
    assert len([item for item in forks if isinstance(item, list)]) == 1
    assert (cache / SESSION).exists()


def test_a_named_session_forks_nothing(transcript, cache, monkeypatch):
    monkeypatch.setattr(hook.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("forked"))
    path = transcript(user("hello"), {"type": "custom-title", "customTitle": "mine", "sessionId": SESSION})
    hook.start({"session_id": SESSION, "transcript_path": path})
    assert not (cache / SESSION).exists()

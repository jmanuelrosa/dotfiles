"""Pi's anchor commands save and display notes without sending a model prompt."""

import json
import os
import shutil
import subprocess

import pytest
from dotkit.testing import PI_EXTENSIONS, REPO

EXTENSION = PI_EXTENSIONS / "cc-anchor" / "index.ts"
BOARD = REPO / "roles/ai/files/harness/hooks/anchor-board.sh"

DRIVER = """
const commands = {};
const handlers = {};
const notices = [];
const views = [];
const boards = [];
let branch = [];
let widget;
const pi = {
  registerCommand: (name, { handler }) => { commands[name] = handler; },
  on: (event, handler) => { (handlers[event] ??= []).push(handler); },
  appendEntry: (customType, data) => branch.push({ type: "custom", customType, data }),
  exec: async () => ({ stdout: "fix/test" }),
};
const ctx = {
  hasUI: true,
  mode: "tui",
  cwd: "/work/pi-project",
  sessionManager: { getBranch: () => branch, getSessionFile: () => persistent ? "session.jsonl" : undefined },
  ui: {
    theme: { fg: (_color, text) => text, bold: (text) => text },
    setWidget: (_key, rows) => { widget = rows; },
    notify: (message) => notices.push(message),
    select: (title, items) => boards.push({ title, items }),
  },
};
register(pi);
for (const step of steps) {
  if (step.limit !== undefined) branch = branch.slice(0, step.limit);
  if (step.command) await commands[step.command](step.args ?? "", ctx);
  else for (const handler of handlers[step.event]) await handler({}, ctx);
  views.push(widget ?? null);
}
process.stdout.write(JSON.stringify({ views, notices, boards, entries: branch.length }));
"""


def run(*steps, cache=None, persistent=False):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is needed to execute the extension")
    script = (
        f"import register from {json.dumps(str(EXTENSION))};\n"
        f"const steps = {json.dumps(steps)};\nconst persistent = {json.dumps(persistent)};\n{DRIVER}"
    )
    env = {**os.environ, "XDG_CACHE_HOME": str(cache)} if cache else None
    done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False, env=env)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_anchor_sets_and_reports_the_goal_without_writing_on_read():
    result = run(
        {"command": "anchor"},
        {"command": "anchor", "args": "\n  Fix login loop  \nignore this line"},
        {"command": "anchor"},
    )
    assert result["views"] == [None, ["Fix login loop", "/next <step>"], ["Fix login loop", "/next <step>"]]
    assert result["notices"] == ["No goal yet: /anchor <goal>", "Goal: Fix login loop"]
    assert result["entries"] == 1


def test_next_can_be_set_without_a_goal_and_bare_next_clears_only_the_step():
    result = run(
        {"command": "next", "args": "Add a regression test"},
        {"command": "anchor", "args": "Fix login loop"},
        {"command": "next"},
        {"event": "session_start"},
    )
    assert result["views"] == [
        ["next ›  Add a regression test"],
        ["Fix login loop", "next ›  Add a regression test"],
        ["Fix login loop", "/next <step>"],
        ["Fix login loop", "/next <step>"],
    ]
    assert result["entries"] == 3


def test_clearing_the_only_note_removes_the_widget():
    result = run({"command": "next", "args": "One more test"}, {"command": "next", "args": "  "})
    assert result["views"] == [["next ›  One more test"], None]


def test_pasted_ansi_is_not_rendered_as_terminal_control_sequences():
    result = run({"command": "next", "args": "\x1b[2JAdd a test"})
    assert result["views"] == [["next ›  Add a test"]]


def test_board_reads_claude_and_publishes_pi_notes_until_shutdown(tmp_path):
    env = {**os.environ, "XDG_CACHE_HOME": str(tmp_path)}
    subprocess.run(
        [str(BOARD), "publish", "claude", "claude-test"],
        input=json.dumps({"status": "waiting", "project": "claude-project", "goal": "Review the port"}),
        env=env,
        text=True,
        check=True,
    )
    result = run(
        {"event": "session_start"},
        {"command": "next", "args": "Add a regression test"},
        {"command": "board"},
        {"event": "session_shutdown"},
        {"command": "board"},
        cache=tmp_path,
        persistent=True,
    )
    before, after = [board["items"] for board in result["boards"]]
    assert "[Claude]" in before[0] and "Review the port" in before[0]
    assert "[Pi]" in before[1] and "Add a regression test" in before[1]
    assert after == [before[0]]


def test_session_start_and_tree_restore_only_the_active_history():
    result = run(
        {"command": "anchor", "args": "Fix login loop"},
        {"command": "next", "args": "Add a regression test"},
        {"event": "session_start"},
        {"event": "session_tree", "limit": 1},
        {"event": "session_start", "limit": 0},
    )
    assert result["views"][2:] == [
        ["Fix login loop", "next ›  Add a regression test"],
        ["Fix login loop", "/next <step>"],
        None,
    ]

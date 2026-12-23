"""Pi reports hard policy refusals without changing what the guardrails block."""

import json
import shutil
import subprocess
import sys

import pytest
from dotkit.testing import PI_EXTENSIONS
from harnessgen import emit_pi

GUARDRAILS_EVENT = "guardrails:policy-deny"
PERMISSION_EVENT = "permissions:decision"
PRIVATE = "private payload at /private/path"

GATE = '''
import json
import sys

payload = json.load(sys.stdin)["tool_input"]
case = payload.get("command", payload.get("new_string"))
if case == "hard refusal":
    print("private payload at /private/path", file=sys.stderr)
    sys.exit(2)
if case == "hook error":
    print("private payload at /private/path", file=sys.stderr)
    sys.exit(1)
if case == "invalid output":
    print("{")
    sys.exit(0)
decisions = {"structured refusal": "deny", "ask first": "ask"}
if case in decisions:
    print(json.dumps({"hookSpecificOutput": {
        "permissionDecision": decisions[case], "permissionDecisionReason": "private payload at /private/path",
    }}))
'''

DRIVER = """
import { EventEmitter } from "node:events";
const bus = new EventEmitter();
const handlers = new Map();
const commands = new Map();
const notices = [];
const views = [];
const refusals = [];
const reports = [];
let branch = [];
let widget;
let breakEmit = false;
const pi = {
  events: {
    on: (event, handler) => { bus.on(event, handler); return () => bus.off(event, handler); },
    emit: (event, data) => {
      if (event === "guardrails:policy-deny") reports.push(data);
      if (breakEmit) throw new Error("observer failed");
      bus.emit(event, data);
    },
  },
  on: (event, handler) => handlers.set(event, [...handlers.get(event) ?? [], handler]),
  registerCommand: (name, { handler }) => commands.set(name, handler),
  appendEntry: (customType, data) => branch.push({
    type: "custom", customType, data, timestamp: new Date(branch.length * 1000).toISOString(),
  }),
};
const ctx = {
  cwd: process.cwd(),
  hasUI: true,
  sessionManager: { getBranch: () => branch },
  ui: {
    confirm: async () => false,
    setStatus: () => {},
    setWidget: (_key, rows) => { widget = rows; },
    notify: (message) => notices.push(message),
  },
};
async function lifecycle(event) {
  for (const handler of handlers.get(event) ?? []) await handler({}, ctx);
}
registerGuardrails(pi);
registerSteps(pi);
await lifecycle("session_start");
for (const action of actions) {
  if (action.tool) {
    const input = action.tool === "edit"
      ? { path: "/private/path", edits: [{ oldText: "secret original", newText: action.input }] }
      : { command: action.input };
    breakEmit = !!action.breakEmit;
    ctx.hasUI = action.hasUI ?? true;
    for (const handler of handlers.get("tool_call") ?? []) {
      refusals.push((await handler({ toolName: action.tool, input }, ctx)) ?? null);
    }
    ctx.hasUI = true;
    breakEmit = false;
  } else if (action.broadcast) {
    pi.events.emit(action.broadcast, action.data);
  } else if (action.result) {
    for (const handler of handlers.get("tool_result") ?? []) await handler(action.result, ctx);
  } else if (action.command !== undefined) {
    await commands.get("steps")(action.command, ctx);
  } else if (action.event) {
    branch = branch.slice(0, action.limit);
    widget = undefined;
    await lifecycle(action.event);
  }
  views.push(widget ?? null);
}
process.stdout.write(JSON.stringify({ branch, notices, views, refusals, reports }));
"""


@pytest.fixture
def run(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is needed to execute the extensions")

    package = tmp_path / "node_modules/@earendil-works/pi-coding-agent"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"exports":"./index.mjs"}')
    (package / "index.mjs").write_text(
        'export const getAgentDir = () => ".";\n'
        'export const isToolCallEventType = (name, event) => event.toolName === name;\n'
    )
    guardrails = tmp_path / "adapters/pi/extensions/guardrails/index.ts"
    guardrails.parent.mkdir(parents=True)
    shutil.copyfile(PI_EXTENSIONS / "guardrails/index.ts", guardrails)
    table = tmp_path / emit_pi.HOOKS
    table.parent.mkdir(parents=True)
    table.write_text(json.dumps({
        "pre_tool": [{"id": "test-hook", "kind": "gate", "tools": ["bash", "edit"], "script": "gate.py"}],
    }))
    gate = tmp_path / "hooks/gate.py"
    gate.parent.mkdir()
    gate.write_text(f"#!{sys.executable}\n{GATE}")
    gate.chmod(0o755)
    steps = PI_EXTENSIONS / "cc-steps/index.ts"

    def run_actions(*actions):
        script = (
            f"import registerGuardrails from {json.dumps(str(guardrails))};\n"
            f"import registerSteps from {json.dumps(str(steps))};\n"
            f"const actions = {json.dumps(actions)};\n{DRIVER}"
        )
        done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    return run_actions


def test_hard_hook_denials_are_reported_in_order_without_copying_private_input(run):
    result = run(
        {"tool": "bash", "input": "hard refusal"},
        {"tool": "edit", "input": "structured refusal"},
        {"command": ""},
    )
    assert result["refusals"] == [{"block": True, "reason": PRIVATE}] * 2
    expected = [{"tool": "Bash", "category": "guardrails"}, {"tool": "Edit", "category": "guardrails"}]
    assert result["reports"] == expected
    assert [entry["data"] for entry in result["branch"]] == expected
    assert result["views"] == [["Policy refusals: 1"], ["Policy refusals: 2"], ["Policy refusals: 2"]]
    assert result["notices"] == [
        "1970-01-01T00:00:00.000Z  Bash (guardrails)\n1970-01-01T00:00:01.000Z  Edit (guardrails)",
    ]


def test_hook_errors_and_unapproved_asks_remain_blocked_but_unreported(run):
    result = run(
        {"tool": "bash", "input": "hook error"},
        {"tool": "bash", "input": "invalid output"},
        {"tool": "bash", "input": "ask first"},
        {"tool": "bash", "input": "ask first", "hasUI": False},
        {"tool": "bash", "input": "allowed"},
    )
    blocks = result["refusals"]
    assert [block["block"] for block in blocks[:-1]] == [True] * 4
    assert "Guardrails hook" in blocks[0]["reason"]
    assert "Guardrails failed:" in blocks[1]["reason"]
    assert "Declined at the confirmation prompt" in blocks[2]["reason"]
    assert "no UI to confirm" in blocks[3]["reason"]
    assert blocks[-1] is None
    assert result["reports"] == result["branch"] == []


def test_observer_failure_does_not_change_the_original_refusal(run):
    result = run({"tool": "bash", "input": "hard refusal", "breakEmit": True})
    assert result["refusals"] == [{"block": True, "reason": PRIVATE}]
    assert result["branch"] == []


def test_only_explicit_permission_policy_denials_are_projected_to_safe_labels(run):
    result = run(
        *({"broadcast": PERMISSION_EVENT, "data": {"result": "deny", "surface": "bash", "resolution": reason}}
          for reason in ("gate_error", "confirmation_unavailable", "user_denied", "authorizer_denied")),
        {"broadcast": PERMISSION_EVENT, "data": {"result": "allow", "surface": "bash", "resolution": "policy_deny"}},
        {"broadcast": PERMISSION_EVENT, "data": {
            "result": "deny", "resolution": "policy_deny", "surface": "bash",
            "value": PRIVATE, "matchedPattern": PRIVATE, "origin": {"file": PRIVATE},
        }},
        {"broadcast": PERMISSION_EVENT, "data": {"result": "deny", "resolution": "policy_deny", "surface": PRIVATE}},
        {"broadcast": GUARDRAILS_EVENT, "data": {"category": "guardrails", "tool": PRIVATE}},
        {"broadcast": GUARDRAILS_EVENT, "data": {"category": "gate_error", "tool": "Bash"}},
        {"result": {"toolName": "bash", "isError": True, "content": PRIVATE}},
        {"command": ""},
    )
    assert [entry["data"] for entry in result["branch"]] == [
        {"tool": "Bash", "category": "permission-system"}, {"tool": "Other", "category": "permission-system"},
    ]
    assert PRIVATE not in json.dumps(result["notices"])
    assert result["views"][-1] == ["Policy refusals: 2"]


def test_late_permission_decisions_are_not_added_after_shutdown(run):
    result = run(
        {"event": "session_shutdown"},
        {"broadcast": "permissions:decision", "data": {"result": "deny", "resolution": "policy_deny", "surface": "bash"}},
    )
    assert result["branch"] == []


def test_clear_appends_a_reset_and_rebuilds_only_from_the_active_branch(run):
    result = run(
        {"tool": "bash", "input": "hard refusal"},
        {"command": ""},
        {"command": "clear"},
        {"command": ""},
        {"tool": "edit", "input": "structured refusal"},
        {"event": "session_start", "limit": 3},
        {"command": ""},
    )
    assert len(result["branch"]) == 3
    assert result["branch"][0]["data"] == {"tool": "Bash", "category": "guardrails"}
    assert result["branch"][2]["data"] == {"tool": "Edit", "category": "guardrails"}
    assert result["views"] == [
        ["Policy refusals: 1"], ["Policy refusals: 1"], None, None,
        ["Policy refusals: 1"], ["Policy refusals: 1"], ["Policy refusals: 1"],
    ]
    assert "Bash" not in result["notices"][-1]
    assert "Edit" in result["notices"][-1]

    sibling = run(
        {"tool": "bash", "input": "hard refusal"},
        {"command": "clear"},
        {"event": "session_start", "limit": 2},
        {"event": "session_tree", "limit": 1},
        {"command": ""},
        {"event": "session_tree", "limit": 0},
    )
    assert sibling["views"][-4:] == [None, ["Policy refusals: 1"], ["Policy refusals: 1"], None]
    assert "Bash" in sibling["notices"][-1]

"""An unnamed pi session is named from its first prompt once the first turn completes, and a chosen name is never lost.

The extension is driven in node against a fake pi, because the cases worth asserting are
orderings: a `/name` or a session switch that lands while the title request is still out.
"""

import json
import shutil
import subprocess

import pytest
from dotkit.testing import PI, PI_EXTENSIONS

EXTENSION = PI_EXTENSIONS / "cc-session-title" / "index.ts"
TITLE_MODEL = json.loads((PI / "model-routing.json").read_text())["redirects"]["haiku"]

DRIVER = """
const handlers = {};
const requests = [];
const notices = [];
let name = scenario.name;
const pi = {
  on: (event, handler) => { handlers[event] = handler; },
  getSessionName: () => name,
  setSessionName: (next) => { name = next; },
};
const ctx = {
  mode: scenario.mode ?? "tui",
  ui: { notify: (message, level) => { notices.push([message, level]); } },
  modelRegistry: {
    find: (provider, id) => (scenario.noModel ? undefined : { provider, id }),
    streamSimple: (model, context) => {
      requests.push({ model: model.provider + "/" + model.id, prompt: context.messages[0].content });
      return { result: async () => {
        await new Promise((resolve) => setTimeout(resolve, 5));
        return scenario.reply;
      } };
    },
  },
};
register(pi);
for (const step of scenario.steps) {
  if (step.rename) name = step.rename;
  else if (step.settle) await new Promise((resolve) => setTimeout(resolve, 30));
  else await handlers[step.event]({ source: "interactive", ...step }, ctx);
}
await new Promise((resolve) => setTimeout(resolve, 30));
process.stdout.write(JSON.stringify({ name: name ?? null, requests, notices }));
"""

PROMPT = {"event": "input", "text": "why does the login page loop?"}
TURN_END = {"event": "agent_end"}
SETTLE = {"settle": True}


def says(text):
    return {"stopReason": "stop", "content": [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": text}]}


def run(*steps, reply=None, **scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is needed to execute the extension")
    scenario = {"steps": steps, "reply": reply or says("Login redirect loop"), **scenario}
    script = f"import register from {json.dumps(str(EXTENSION))};\nconst scenario = {json.dumps(scenario)};\n{DRIVER}"
    done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_first_completed_turn_names_the_session_on_the_cheap_model():
    result = run(PROMPT, TURN_END)
    assert result["name"] == "Login redirect loop"
    assert result["requests"] == [{"model": TITLE_MODEL, "prompt": PROMPT["text"]}]
    assert result["notices"] == []


def test_the_name_waits_for_the_first_turn_to_complete():
    assert run(PROMPT) == {"name": None, "requests": [], "notices": []}


def test_a_named_session_makes_no_request():
    assert run(PROMPT, TURN_END, name="mine") == {"name": "mine", "requests": [], "notices": []}


def test_later_turns_make_no_second_request():
    assert len(run(PROMPT, TURN_END, PROMPT, TURN_END)["requests"]) == 1


def test_a_name_given_while_the_request_is_out_wins():
    assert run(PROMPT, TURN_END, {"rename": "mine"})["name"] == "mine"


def test_a_title_never_lands_on_the_next_session():
    result = run(PROMPT, TURN_END, {"event": "session_shutdown"})
    assert result["name"] is None
    assert result["notices"] == []


def test_the_title_is_cleaned_to_one_line():
    assert run(PROMPT, TURN_END, reply=says('"Fix the\n login loop"\n'))["name"] == "Fix the login loop"


@pytest.mark.parametrize("failure", [
    {"reply": {"stopReason": "error", "errorMessage": "limit", "content": []}},
    {"reply": says("  ")},
    {"noModel": True},
])
def test_a_failure_warns_and_leaves_the_session_unnamed(failure):
    result = run(PROMPT, TURN_END, **failure)
    assert result["name"] is None
    assert [level for _, level in result["notices"]] == ["warning"]


def test_a_failure_is_not_retried_on_a_later_turn():
    failed = {"stopReason": "error", "content": []}
    assert len(run(PROMPT, TURN_END, PROMPT, TURN_END, reply=failed)["requests"]) == 1


@pytest.mark.parametrize("step, scenario", [
    ({**PROMPT, "source": "extension"}, {}),
    ({**PROMPT, "text": "  "}, {}),
    (PROMPT, {"mode": "print"}),
])
def test_only_a_typed_prompt_is_titled(step, scenario):
    assert run(step, TURN_END, **scenario)["requests"] == []

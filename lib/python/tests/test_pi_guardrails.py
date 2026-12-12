"""The pi guardrails extension drives the claude hooks, and reimplements none of them.

There is no TypeScript suite here, and the extension is the kind of file that fails quietly:
every one of its couplings is a string agreed with a python script it spawns. A renamed hook,
a renamed payload key, a third gated skill, or a reworded refusal all leave an extension that
loads, runs on every tool call, and simply never blocks anything. Pi reports nothing, because
from Pi's side a guardrail that allows everything looks exactly like one that found nothing
wrong.

So the assertions here are the agreement itself, read off both sides: whatever the extension
writes into a hook's stdin, that hook must read; whatever it looks for in a hook's output, that
hook must print. Plus the rule that keeps the agreement small, which is that the logic stays in
python. The moment this file has to know how a dash is counted, the extension has stopped being
an adapter.

Which hooks run, and in what order, is no longer the extension's to say: it reads
generated/hooks.json, rendered from policy/hooks.toml like Claude's settings.hooks. So the
lists below are derived from that table rather than typed, and what is asserted of the source
is only what it does with an entry.

The extension also carries rtk, whose failure is quieter still. rtk rewrites a command rather
than refusing one, so a broken bridge there does not leave a gate that never blocks: it leaves a
session where nothing is proxied and nothing says so. Its assertions are the same kind, read off
the hook table, settings.json and statusline.sh rather than off a hook, plus the one that is really about
guardrails.ts as a whole: the rewrite has to happen after every gate has read the command.
"""

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from dotkit.testing import (
    CLAUDE,
    CLAUDE_SETTINGS,
    HOOKS,
    PI,
    PI_EXTENSIONS,
    REPO,
    STATUSLINE_VOCABULARY,
)
from harnessgen import emit_pi, manifest

EXTENSION = PI_EXTENSIONS / "guardrails" / "index.ts"
TASKS = REPO / "roles/ai/tasks/main.yml"
# The glyphs and wording the rtk toggle and the cursor badge share with statusline.sh.
VOCABULARY = STATUSLINE_VOCABULARY
VOCAB = json.loads(VOCABULARY.read_text())
SETTINGS = CLAUDE_SETTINGS
STATUSLINE = CLAUDE / "statusline.sh"
APPEND_SYSTEM = PI / "APPEND_SYSTEM.md"
FISH_CONFIG = REPO / "roles/shell/files/fish/config.fish"
HOOK_TABLE = manifest.find_root(PI) / emit_pi.HOOKS
TABLE = json.loads(HOOK_TABLE.read_text())
PRE_TOOL = TABLE["pre_tool"]
PROMPT_SUBMIT = TABLE.get("prompt_submit", [])
REWRITE = next(entry for entry in PRE_TOOL if entry["kind"] == "rewrite")

# The variable that decides whether any of this runs at all under the cursor provider. Cursor's
# host tools do the work by default and pi's builtins are hidden from its bridge, so no gate here
# sees a `tool_call`. Named once, and read off the three files that have to agree about it.
EXPOSE = "PI_CURSOR_EXPOSE_BUILTIN_TOOLS"

# The bash gates the rewrite has to come after, in the order guard() runs them. rtk is a gate in
# position only, so this list is what that position means.
GATES = tuple(e["script"] for e in PRE_TOOL if e["kind"] == "gate" and "bash" in e["tools"])

# Every hook the extension drives, and what each one reads out of the event it is handed. The
# direction is what matters: a key a hook reads and the extension never sends is a field the
# hook finds empty, which reads to it as a call with nothing to object to.
#
# Three of the five read `tool_name`: the em dash gate, which routes Write from Edit, and the
# cloud and CLI egress gates, which check it rather than trusting a matcher. git-skill-gate and
# pre-commit-verify are routed by a `matcher` in settings.json and never see a tool they were
# not meant for. The extension sends every field to all five anyway, since the payload is a
# claude PreToolUse event and a faithful one costs nothing, but a field nobody reads is not a
# contract and is not listed here.
CONTRACTS = {
    "agent-dispatch-gate.sh": ("tool_input", "cwd", "subagent_type", "workflow"),
    "em-dash-gate.sh": ("tool_name", "tool_input", "cwd", "Write", "Edit", "file_path", "content",
                        "old_string", "new_string"),
    "git-skill-gate.sh": ("tool_input", "cwd", "command", "transcript_path", "attributionSkill"),
    "pre-commit-verify.sh": ("tool_input", "cwd", "command"),
    # Reads `tool_name` like the em dash gate, because in claude it is matched on Bash but
    # routed unconditionally, so it checks the tool itself. It never reads `cwd`.
    "cloud-readonly-gate.sh": ("tool_name", "tool_input", "command"),
    "cli-egress-gate.sh": ("tool_name", "tool_input", "command"),
}

# The same direction for the gates `guardPrompt` drives on `input`, which are handed Claude's
# UserPromptSubmit fields rather than a tool call.
PROMPT_CONTRACTS = {
    "dependency-skill-gate.sh": ("prompt",),
    "context-nudge.sh": ("session_id",),
}

# The fingerprints of each hook's own logic. Written as escapes for the two dash characters so
# this file, like the gate it guards, can be edited without tripping the gate.
DUPLICATION = (
    "\u2014",
    "\u2013",
    "u2014",
    "u2013",
    "no-verify",
    "Co-Authored-By",
    "--show-toplevel",
    "hooks/pre-commit",
    "package.json",
)


@pytest.fixture(scope="module")
def source():
    return EXTENSION.read_text()


def hook_source(name):
    return (HOOKS / name).read_text()


def test_the_extension_ships():
    assert EXTENSION.is_file(), f"{EXTENSION.relative_to(REPO)} is missing"


def test_the_hop_to_the_hooks_resolves(source):
    """The hook path starts at the symlink target, not the installed extension directory."""
    line = next(line for line in source.splitlines() if line.startswith("const HOOKS_DIR"))
    hop = re.findall(r'"([^"]+)"', line)
    assert hop, "HOOKS_DIR no longer joins literal path segments; this test cannot follow it"
    assert EXTENSION.parent.joinpath(*hop).resolve() == HOOKS.resolve()


def test_the_hop_to_the_hook_table_resolves(source):
    """The generated hook table must resolve from the extension's real location."""
    line = next(line for line in source.splitlines() if line.startswith("const HOOK_TABLE_PATH"))
    hop = re.findall(r'"([^"]+)"', line)
    assert EXTENSION.parent.joinpath(*hop).resolve() == HOOK_TABLE.resolve()


@pytest.mark.parametrize("name", sorted(CONTRACTS))
def test_each_driven_hook_exists(name):
    scripts = {entry.get("script") for entry in PRE_TOOL}
    assert name in scripts, f"{name} is no longer in the table the extension runs"
    assert (HOOKS / name).is_file(), f"the extension spawns {name}, which is not in {HOOKS.name}/"
    assert os.access(HOOKS / name, os.X_OK), f"the extension spawns {name}, which is not executable"


def test_every_gate_in_the_table_has_a_contract():
    """A hook added to policy/hooks.toml for pi is spawned with the payload above whether or not
    anyone checked it reads those keys, so it has to be listed in CONTRACTS to land."""
    gates = {entry["script"] for entry in PRE_TOOL if entry["kind"] == "gate"}
    assert gates == set(CONTRACTS)


@pytest.mark.parametrize("name", sorted(PROMPT_CONTRACTS))
def test_each_driven_prompt_hook_exists(name):
    scripts = {entry.get("script") for entry in PROMPT_SUBMIT}
    assert name in scripts, f"{name} is no longer in the prompt_submit table the extension runs"
    assert (HOOKS / name).is_file(), f"the extension spawns {name}, which is not in {HOOKS.name}/"


def test_every_prompt_gate_in_the_table_has_a_contract():
    gates = {entry["script"] for entry in PROMPT_SUBMIT if entry["kind"] == "gate"}
    assert gates == set(PROMPT_CONTRACTS)


def test_prompt_gates_run_before_skill_expansion(source):
    """`input` is the one pi event that sees `/skill:name` as typed; turn_start sees it expanded,
    where no gate could tell a typed invocation from a skill's own body."""
    assert 'pi.on("input"' in source


def test_the_lint_gate_runs_last():
    """The table is pi's run order and a refusal stops it, so the cheap parses come first and
    pre-commit-verify does not spend a project's full lint on a command another gate refuses."""
    assert GATES[-1] == "pre-commit-verify.sh"


def test_the_transcript_goes_to_the_gate_that_reads_it(source):
    """The one per-id shim. Keyed by id, so a renamed id in the table leaves git-skill-gate with
    no transcript, which it reads as a parse failure and allows."""
    gate = re.search(r'TRANSCRIPT_GATE = "([^"]+)"', source).group(1)
    entry = next(e for e in PRE_TOOL if e["id"] == gate)
    assert entry["script"] == "git-skill-gate.sh"


@pytest.mark.parametrize(
    ("name", "key"),
    [(name, key) for name, keys in sorted({**CONTRACTS, **PROMPT_CONTRACTS}.items()) for key in keys],
)
def test_a_key_the_hook_reads_is_a_key_the_extension_sends(name, key, source):
    assert key in hook_source(name), f"{name} no longer reads {key!r}; this contract is stale"
    assert key in source, (
        f"{name} reads {key!r}, which the extension does not send. A hook sees a missing field as "
        f"an absent one, so this is a gate that runs and finds nothing to block."
    )


def test_the_gated_skills_match_the_hook(source):
    """git-skill-gate decides which command needs which skill; the extension only reports which
    skills the session is in. A skill the hook gates and the extension never looks for is one
    whose commands can never be run in pi at all, since the gate would see an empty window."""
    block = re.search(r"SKILLS_FOR_SUBCOMMAND = \{(.*?)\n\}", hook_source("git-skill-gate.sh"), re.DOTALL)
    gated = set(re.findall(r'\{"([^"]+)"\}', block.group(1)))
    listed = set(re.findall(r'"([^"]+)"', re.search(r"GATED_SKILLS = \[(.*?)\]", source).group(1)))
    assert listed == gated


def test_the_translated_refusal_is_one_the_hook_prints(source):
    """The hook names Claude's /commit skill and ~/.claude/settings.json, so the extension
    appends Pi's explicit skill spelling. It finds that message by a phrase, and a reworded hook
    would leave the caller without the harness translation."""
    phrase = re.search(r'message\.includes\("([^"]+)"\)', source).group(1)
    assert phrase in hook_source("git-skill-gate.sh")


@pytest.mark.parametrize("fingerprint", DUPLICATION)
def test_no_hook_logic_is_reimplemented(fingerprint, source):
    """The one rule that keeps the couplings above countable.

    Each of these is a piece of a hook's decision: the dash characters em-dash-gate counts, the
    flag and the attribution line git-skill-gate refuses, the probes pre-commit-verify uses to
    find a project's lint. In TypeScript any of them is a second implementation, untested, that
    disagrees with the python one the first time either changes.
    """
    assert fingerprint not in source, (
        f"guardrails.ts contains {fingerprint!r}, which belongs to a hook's own logic. The "
        f"extension maps events onto hook payloads and nothing else."
    )


def test_the_ask_tier_is_read_from_the_hook_and_refused(source):
    """Claude has three answers to a PreToolUse hook and pi has two.

    cloud-readonly-gate's middle tier is the broad one, every non-read-only cloud
    command, and it arrives as JSON on stdout with exit 0. Exit status alone therefore
    reports the same thing for `ask` and for `allow`, so an extension that only checked
    the code would let the whole tier through while looking like it had bridged the gate.
    """
    assert "permissionDecision" in source, "the ask tier is not read at all"
    assert '"ask"' in source, "nothing distinguishes ask from allow"
    # The hook is the one that decides; the extension only maps the decision.
    hook = hook_source("cloud-readonly-gate.sh")
    assert '"permissionDecision": "ask"' in hook
    assert "permissionDecisionReason" in hook and "permissionDecisionReason" in source


def test_stdout_is_captured_or_the_ask_tier_cannot_be_seen(source):
    """The gate reports `ask` on stdout, so ignoring stdout silently drops the tier."""
    assert 'stdio: ["pipe", "pipe", "pipe"]' in source, "stdout is not captured"


def test_the_ask_tier_is_put_to_the_person_and_refused_without_one(source):
    """Claude's permission prompt is a confirm dialog in pi, and a session with no UI refuses, as
    Claude's print mode does, rather than reading an unanswerable question as a yes."""
    assert "ctx.ui.confirm" in source
    assert "ctx.hasUI" in source
    assert "no UI to confirm in" in source


def test_the_rtk_opt_in_is_read_before_anything_is_spawned(source):
    """RTK_ENABLE is a per-shell opt-in and nothing in the repo exports it, so a session that did
    not opt in must not be rewritten. Read before the spawn rather than after, because the check
    is also what keeps an unset variable from costing a child process on every command."""
    assert REWRITE["requires_env"] == "RTK_ENABLE"
    call = re.search(r"async function rewriteCommand\(.*?\n\}", source, re.DOTALL).group(0)
    assert "process.env[entry.requires_env]" in call, "the opt-in is not read at all"
    assert call.index("requires_env") < call.index("spawnJson"), "the opt-in is read after the spawn"


def test_rtk_is_reached_through_the_target_claude_uses(source):
    """`hook check` prints the bare rewritten command and would be less code here, but it is a dry
    run: rtk's own audit and tee side effects do not fire, which would quietly make RTK_HOOK_AUDIT
    dead weight in pi while it still means something in claude."""
    assert REWRITE["exec"] == ["rtk", "hook", "claude"]


def test_the_audit_variable_matches_the_one_claude_sets(source):
    """Claude sets it in a settings `env` block. Pi's settings have no `env` block at all, so the
    variable has to reach rtk through the child env, and a value that drifts from claude's would
    mean the same tool auditing one harness and not the other."""
    value = json.loads(SETTINGS.read_text())["env"]["RTK_HOOK_AUDIT"]
    assert REWRITE["env"]["RTK_HOOK_AUDIT"] == value
    assert "...entry.env" in source, "the table's env never reaches the spawn"


def test_the_rewrite_is_applied_by_mutation(source):
    """`ToolCallEventResult` carries a block and a reason and nothing else, and pi's own note on
    the field says to mutate `event.input` instead. A rewrite that were returned would be silently
    discarded, leaving an extension that spawns rtk on every command and changes nothing."""
    assert "updatedInput" in source, "the rewritten command is never read"
    assert "event.input.command = " in source, "the rewrite is not applied"


def test_the_rewrite_runs_after_every_gate(source):
    """The reason rtk lives in this file rather than in an extension of its own.

    Pi loads extensions in readdir order and runs every tool_call handler in that order, so a
    separate file could rewrite the command before these gates read it. A gate handed
    `rtk git commit` instead of `git commit` is one that has stopped matching, and nothing about
    it looks broken from the outside: the extension loads, the hook runs, the command is allowed.
    Inside one handler the ordering settings.json states is a property of this file.
    """
    guard = re.search(r"async function guard\(.*?\n\}", source, re.DOTALL).group(0)
    assert guard.index("await runGate(") < guard.index("await rewriteCommand("), (
        "a rewrite is applied before the gates read the command, which disarms them"
    )


def test_the_footer_mirrors_the_claude_statusline(source):
    """A rewrite the caller cannot see is worse than no rewrite, so both harnesses show the same
    toggle. The same glyph and the same words on purpose: a second vocabulary for one state across
    two harnesses costs the recognition the segment exists for.

    They now read it from statusline.json instead of both typing it, so what this asserts is that
    neither has gone back to a literal, and that the file still carries what each of them asks
    for by name."""
    segment = re.search(r"def rtk_segment\(\):.*?(?=\ndef )", STATUSLINE.read_text(), re.DOTALL).group(0)
    for key in ("rtkOn", "rtkOff"):
        assert key in VOCAB["labels"], f"statusline.json no longer carries {key}"
        assert f'word("{key}")' in source and f"word('{key}')" in segment
    assert 'glyph("rtk")' in source and "glyph('rtk')" in segment
    for mark in (VOCAB["glyphs"]["rtk"], VOCAB["labels"]["rtkOff"]):
        assert mark not in source, f"{mark!r} is hardcoded in guardrails.ts again"
        assert mark not in segment, f"{mark!r} is hardcoded in statusline.sh again"
    # Namespaced for the reason velocity.ts records: statuses are keyed and last writer wins, and
    # herdr installs its own extension into the same directory.
    key = re.search(r'RTK_STATUS_KEY = "([^"]+)"', source).group(1)
    assert key.startswith("dotfiles-") and key != "dotfiles-velocity"


def test_the_shell_exposes_pi_builtins_to_cursor(source):
    """Without this export the whole file is decoration under the cursor provider: Cursor's own
    host tools run the command, no `tool_call` is emitted, and every gate below goes unrun while
    the session reads exactly like one where each command was checked. It lives in config.fish
    because pi's settings.json has no `env` block, which is the same reason the rtk spawn carries
    RTK_HOOK_AUDIT itself."""
    assert f"set -gx {EXPOSE} 1" in FISH_CONFIG.read_text()
    assert EXPOSE in source, "the footer cannot report a variable it does not read"


def test_the_system_prompt_steers_onto_the_bridged_tools(source):
    """The export only *offers* `pi__bash` beside Cursor's native shell; pi's own --no-tools and
    --exclude-tools act on pi's registry and cannot retire a Cursor host tool. So the instruction
    is the other half of the exposure, and dropping it leaves the gates reachable but unused."""
    assert "pi__" in APPEND_SYSTEM.read_text()


def test_the_role_installs_the_extension():
    """Pi discovers extensions by directory, so both halves are needed and neither is loud when
    missing: no directory means the link task writes into a path that does not exist, and no link
    task means a directory pi finds empty."""
    tasks = TASKS.read_text()
    assert ".pi/agent/extensions" in tasks
    assert 'loop: "{{ PI_EXTENSIONS }}"' in tasks


# --- the extension, executed ---------------------------------------------------

# Everything above reads the source as a string, which is the right shape for a contract with
# another file and the wrong shape for logic. Two functions here decide whether a gate opens,
# and a grep cannot tell a working one from a broken one: the skill window silently expiring is
# exactly the kind of bug that leaves every assertion above green. So these run the real thing,
# by the same technique test_pi_discovery.py uses on pi's own loader.

PI_PACKAGE = "@earendil-works/pi-coding-agent"
HTTPS_PUSH = (
    "git -c url.https://github.com/.pushInsteadOf=git@github.com: "
    "-c credential.helper= -c 'credential.helper=!gh auth git-credential' "
    "push -u origin feature/reylo-query-trial"
)

# The private functions the executed half drives, re-exported into a copy of the extension.
DRIVEN = (
    "activeSkills", "writeTranscript", "rewriteCommand", "rtkStatus", "cursorStatus", "PRE_TOOL",
    "spawnJson", "runHook", "guard", "guardPrompt", "payloadFor",
)


def pi_package():
    """The installed pi package, found through the `pi` on PATH rather than a pinned cellar path."""
    binary = shutil.which("pi")
    if binary is None:
        return None
    root = Path(binary).resolve().parent.parent
    for candidate in (
        root / "lib/node_modules" / PI_PACKAGE,
        root / "libexec/lib/node_modules" / PI_PACKAGE,
    ):
        if candidate.is_dir():
            return candidate
    return None


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    """A directory the extension can be imported from, with pi resolvable.

    The file is written rather than linked because node resolves a bare import from the realpath
    of the importing module, so a link would send it looking for node_modules in this checkout.
    """
    package = pi_package()
    if package is None or shutil.which("node") is None:
        pytest.skip("pi and node are needed to execute the extension")
    root = tmp_path_factory.mktemp("guardrails")
    scope = root / "node_modules" / "@earendil-works"
    scope.mkdir(parents=True)
    (scope / "pi-coding-agent").symlink_to(package)
    # The layout mirrors the repo, because the extension reads `../../../../statusline.json` relative
    # to its own realpath: a copy in a flat directory would find no vocabulary and every glyph
    # assertion below would pass against an empty string. Linked rather than copied, so no test
    # can pin a stale duplicate of the file it exists to pin.
    (root / "statusline.json").symlink_to(VOCABULARY)
    table = root / emit_pi.HOOKS
    table.parent.mkdir(parents=True)
    table.symlink_to(HOOK_TABLE)
    extension = root / "adapters" / "pi" / "extensions" / "guardrails" / "index.ts"
    extension.parent.mkdir(parents=True)
    # Re-exported into the copy rather than exported from the extension, so pi's own surface
    # stays the single default export it loads.
    extension.write_text(f"{EXTENSION.read_text()}\nexport {{ {', '.join(DRIVEN)} }};\n")
    return extension


def run_in_node(runner, body, env=None):
    """`body` as an ES module beside the extension, with its stdout parsed as JSON.

    `env` overrides rather than replaces, so a variable this machine happens to export cannot
    decide the result. An empty string is the off state, matching what the extension checks.
    """
    script = f'import {{ {", ".join(DRIVEN)} }} from "{runner}";\n{body}'
    done = subprocess.run(
        # Absolute, because a test that empties PATH to hide rtk would otherwise hide node too.
        [shutil.which("node"), "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        cwd=runner.parent,
        env=None if env is None else {**os.environ, **env},
        check=False,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def branch(user_texts, assistant_after=0):
    """A session branch: the user messages in order, then `assistant_after` entries of work."""
    entries = [{"message": {"role": "user", "content": text}} for text in user_texts]
    entries += [{"message": {"role": "assistant", "content": [{"type": "text", "text": "work"}]}}] * assistant_after
    return entries


def skills_for(runner, entries):
    body = f"""
    const found = activeSkills({{ sessionManager: {{ getBranch: () => ({json.dumps(entries)}) }} }});
    process.stdout.write(JSON.stringify([...found].sort()));
    """
    return run_in_node(runner, body)


def test_agent_dispatch_uses_the_new_tool_input(runner):
    result = run_in_node(runner, '''
      const payload = payloadFor({ toolName: "Agent", input: { subagent_type: "code-review-worker" } },
        { cwd: "/project" });
      process.stdout.write(JSON.stringify(payload));
    ''')
    assert result == {
        "tool_name": "Agent", "tool_input": {"subagent_type": "code-review-worker"},
        "cwd": "/project",
    }


@pytest.mark.parametrize("source", ["inline", "file", "name", "inline-with-name", "file-with-inline"])
def test_workflow_dispatch_inspects_the_actual_script(runner, tmp_path, source):
    script = 'export const meta = { name: "audit", description: "Audit" }; agent("check", { agentType: "code-review-worker" });'
    workflow = tmp_path / (".pi/workflows/audit.js" if source == "name" else "audit.js")
    workflow.parent.mkdir(parents=True, exist_ok=True)
    workflow.write_text(script)
    args = {
        "inline": {"script": script},
        "file": {"scriptPath": workflow.name},
        "name": {"name": "audit"},
        "inline-with-name": {"script": script, "name": "missing"},
        "file-with-inline": {"scriptPath": workflow.name, "script": "not the actual workflow"},
    }[source]
    result = run_in_node(runner, f'''
      const payload = payloadFor({{ toolName: "SubagentWorkflow", input: {json.dumps(args)} }},
        {{ cwd: {json.dumps(str(tmp_path))} }});
      process.stdout.write(JSON.stringify(payload));
    ''')
    assert result == {
        "tool_name": "Agent", "tool_input": {"workflow": script}, "cwd": str(tmp_path),
    }


def test_workflow_dispatch_without_inspectable_source_is_refused(runner):
    result = run_in_node(runner, '''
      try {
        payloadFor({ toolName: "SubagentWorkflow", input: { resumeFromRunId: "wf_example" } },
          { cwd: "/project" });
        process.stdout.write(JSON.stringify(null));
      } catch (error) {
        process.stdout.write(JSON.stringify(error.message));
      }
    ''')
    assert result == "Use script or scriptPath so guardrails can inspect the workflow before dispatch."


@pytest.mark.parametrize("tool_name", ["Agent", "SubagentWorkflow"])
def test_new_dispatch_tools_still_reach_the_gate(runner, tool_name):
    args = {"subagent_type": "test-worker"} if tool_name == "Agent" else {"script": "test-worker"}
    result = run_in_node(runner, f'''
      PRE_TOOL.unshift({{ id: "dispatch-test", kind: "gate", tools: ["subagent"], script: "missing-dispatch-test.sh" }});
      const result = await guard({{ toolName: {json.dumps(tool_name)}, input: {json.dumps(args)} }}, {{ cwd: "/project" }});
      process.stdout.write(JSON.stringify(result ?? null));
    ''')
    assert result["block"] is True
    assert "missing-dispatch-test.sh" in result["reason"]


def test_a_loaded_skill_survives_the_work_it_asks_for(runner):
    """The bug this guards: pi tags the invocation once, so counting every entry expired it
    partway through the flow and git-skill-gate then refused the commit the skill exists to make.
    Real sessions on this machine run 278 and 38 entries past their tag."""
    entries = branch(['<skill name="commit" location="x">go</skill>'], assistant_after=300)
    assert skills_for(runner, entries) == ["commit"]


def test_the_window_still_expires_a_stale_invocation(runner):
    """Bounded, or one /skill:commit would hold the gate open for the rest of the session."""
    entries = branch(['<skill name="commit">go</skill>'] + ["unrelated"] * 40)
    assert skills_for(runner, entries) == []


def test_a_skill_the_session_never_loaded_is_not_found(runner):
    assert skills_for(runner, branch(["please commit this for me"])) == []


def test_the_model_reading_a_skill_file_does_not_open_the_gate(runner):
    """Only the invocation tag on a user message counts, never an assistant message quoting it."""
    entries = [{"message": {"role": "assistant", "content": '<skill name="commit">'}}]
    assert skills_for(runner, entries) == []


def test_both_gated_skills_are_found_together(runner):
    entries = branch(['<skill name="commit">a</skill>', '<skill name="pr">b</skill>'])
    assert skills_for(runner, entries) == ["commit", "pr"]


def test_the_transcript_name_does_not_come_from_the_tool_call(runner):
    """`toolCallId` is provider-supplied, so it is a trust boundary in front of a path: real ids
    already carry a `|`, one with a `/` would fail the write and leave the window unchecked, and
    one starting with `../` would write then unlink outside tmpdir."""
    body = """
    const active = { sessionManager: { getBranch: () => [{ message: { role: "user", content: '<skill name="commit">go</skill>' } }] } };
    const empty = { sessionManager: { getBranch: () => [] } };
    const paths = [await writeTranscript(active), await writeTranscript(empty)];
    process.stdout.write(JSON.stringify(paths));
    """
    first, second = run_in_node(runner, body)
    for path in (first, second):
        assert Path(path).resolve().parent == Path(tempfile.gettempdir()).resolve()
    assert first != second, "a fixed name would collide between concurrent calls"


def test_the_transcript_is_written_even_when_no_skill_is_active(runner):
    """Load-bearing: the hook reads a file it cannot open as a parse failure and allows the
    command, so a missing file would turn the gate off rather than closing it."""
    body = """
    const path = await writeTranscript({ sessionManager: { getBranch: () => [] } });
    const { readFileSync } = await import("node:fs");
    process.stdout.write(JSON.stringify({ exists: true, body: readFileSync(path, "utf8") }));
    """
    assert run_in_node(runner, body) == {"exists": True, "body": ""}


def test_the_transcript_is_the_jsonl_the_hook_parses(runner):
    """Invocation history and active skill stamps use the shared hook's transcript format."""
    body = """
    const entries = ["commit", "pr"].map(skill => ({ message: { role: "user", content: `<skill name="${skill}">go</skill>` } }));
    const path = await writeTranscript({ sessionManager: { getBranch: () => entries } });
    const { readFileSync } = await import("node:fs");
    process.stdout.write(JSON.stringify(readFileSync(path, "utf8").trim().split("\\n")));
    """
    lines = [json.loads(line) for line in run_in_node(runner, body)]
    assert sorted(entry["attributionSkill"] for entry in lines if "attributionSkill" in entry) == ["commit", "pr"]


def rewrite_of(runner, command, enabled=True):
    """What rtk would run instead, or None. Skipped rather than xfailed when rtk is absent: it is
    an opt-in brew formula, so a machine without it is a supported machine."""
    if shutil.which("rtk") is None:
        pytest.skip("rtk is needed to drive the rewrite")
    body = f"""
    const rtk = PRE_TOOL.find((entry) => entry.kind === "rewrite");
    const rewritten = await rewriteCommand(rtk, {json.dumps(command)}, process.cwd());
    process.stdout.write(JSON.stringify(rewritten ?? null));
    """
    return run_in_node(runner, body, env={"RTK_ENABLE": "1" if enabled else ""})


def test_a_command_rtk_proxies_is_rewritten(runner):
    """The whole point, and the half a source grep cannot see: rtk exits 0 whether or not it
    rewrote anything, so an extension reading the exit status would find every command clean."""
    assert rewrite_of(runner, "ls -la") == "rtk ls -la"


def test_the_opt_in_actually_gates_the_rewrite(runner):
    """RTK_ENABLE off has to mean the command runs as written. rtk itself does not consult the
    variable, so this extension is the only thing standing between an opted-out shell and a
    rewritten command."""
    assert rewrite_of(runner, "ls -la", enabled=False) is None


def test_a_command_rtk_leaves_alone_is_left_alone(runner):
    """No rewrite arrives as an empty stdout, not as a non-zero exit or an unchanged command, so
    reading it wrongly would assign `undefined` over a command pi was about to run."""
    assert rewrite_of(runner, "echo hi") is None


def test_a_missing_rtk_leaves_the_command_alone(runner):
    """A missing optional rewriter leaves the command unchanged, unlike a missing gate."""
    body = """
    const rtk = PRE_TOOL.find((entry) => entry.kind === "rewrite");
    const rewritten = await rewriteCommand(rtk, "ls -la", process.cwd());
    process.stdout.write(JSON.stringify(rewritten ?? null));
    """
    assert run_in_node(runner, body, env={"RTK_ENABLE": "1", "PATH": ""}) is None


def status_for(runner, env):
    """The footer segment, with pi's theme stubbed to name the colour it was asked for.

    The colour is part of the contract, not decoration: the off state is the one a caller has to
    be able to overlook, so rendering it at the same weight as the on state would be the bug.
    """
    body = """
    const theme = { fg: (colour, text) => `<${colour}>${text}` };
    process.stdout.write(JSON.stringify(rtkStatus({ ui: { theme } }) ?? null));
    """
    return run_in_node(runner, body, env=env)


def test_the_segment_says_rewrites_are_happening(runner):
    if shutil.which("rtk") is None:
        pytest.skip("rtk is needed for the on and off states")
    assert status_for(runner, {"RTK_ENABLE": "1"}) == (
        f"{VOCAB['glyphs']['rtk']} <success>{VOCAB['labels']['rtkOn']}"
    )


def test_the_segment_says_rewrites_are_not_happening(runner):
    if shutil.which("rtk") is None:
        pytest.skip("rtk is needed for the on and off states")
    assert status_for(runner, {"RTK_ENABLE": ""}) == (
        f"<dim>{VOCAB['glyphs']['rtk']} {VOCAB['labels']['rtkOff']}"
    )


def test_a_machine_without_rtk_shows_no_segment(runner):
    """`off` would describe a toggle that changes nothing, and footer width is the scarce thing.
    PATH is emptied rather than rtk moved, since brew's prefix is not this test's business."""
    assert status_for(runner, {"RTK_ENABLE": "1", "PATH": ""}) is None


def cursor_status_for(runner, provider, env):
    """The cursor badge, with the model and theme pi would hand the extension stubbed."""
    body = f"""
    const theme = {{ fg: (colour, text) => `<${{colour}}>${{text}}` }};
    const model = {json.dumps(provider)} === null ? undefined : {{ provider: {json.dumps(provider)} }};
    process.stdout.write(JSON.stringify(cursorStatus({{ model, ui: {{ theme }} }}) ?? null));
    """
    return run_in_node(runner, body, env=env)


def test_the_badge_says_the_gates_are_not_running(runner):
    """The state nobody can otherwise see: a session where no hook ran is indistinguishable from
    one where every command passed. The warning is painted separately from the badge, so the
    provider still reads as a fact and only the gate half reads as a problem."""
    badge = f"{VOCAB['glyphs']['cursor']} {VOCAB['labels']['cursor']}"
    warning = f"{VOCAB['glyphs']['warning']} {VOCAB['labels']['gatesOff']}"
    assert cursor_status_for(runner, "cursor", {EXPOSE: ""}) == f"<accent>{badge} <warning>{warning}"


def test_exposing_the_builtins_leaves_the_badge_without_a_warning(runner):
    """Not cleared, which is the reversal this badge was changed for: cursor is this machine's
    default provider and the one whose tool calls take a different path through the harness, so
    which side of that line a session is on is worth a word even when the answer is the good one.
    A badge that only ever appears when something is wrong cannot be told apart from one that
    failed to render."""
    badge = f"{VOCAB['glyphs']['cursor']} {VOCAB['labels']['cursor']}"
    assert cursor_status_for(runner, "cursor", {EXPOSE: "1"}) == f"<accent>{badge}"


def test_another_provider_shows_no_badge(runner):
    """Nothing at all, and the exposure is irrelevant here: the badge reports the provider whose
    host tools bypass the gates, and footer width is the scarce thing."""
    assert cursor_status_for(runner, "xai", {EXPOSE: ""}) is None
    assert cursor_status_for(runner, None, {EXPOSE: ""}) is None


def test_the_extension_loads_the_whole_table(runner):
    """The full generated table is loaded without dropping any gate."""
    loaded = run_in_node(runner, "process.stdout.write(JSON.stringify(PRE_TOOL));")
    assert loaded == PRE_TOOL


@pytest.fixture
def isolated_runner(tmp_path, runner):
    (tmp_path / "node_modules").symlink_to(runner.parents[4] / "node_modules")
    extension = tmp_path / "adapters/pi/extensions/guardrails/index.ts"
    extension.parent.mkdir(parents=True)
    extension.write_text(runner.read_text())
    table = tmp_path / emit_pi.HOOKS
    table.parent.mkdir(parents=True)
    table.write_text(json.dumps({
        "pre_tool": [{"id": "test-gate", "kind": "gate", "tools": ["bash"], "script": "gate.py"}],
        "prompt_submit": [{"id": "test-prompt", "kind": "gate", "script": "gate.py"}],
    }))
    (tmp_path / "hooks").mkdir()
    return extension


def write_test_gate(runner, body):
    script = runner.parents[4] / "hooks/gate.py"
    script.write_text(f"#!{sys.executable}\n{body}\n")
    script.chmod(0o755)
    return script


def guarded_call(runner, env=None, session_error=False, *, command="echo harmless", entries=(), cwd=None):
    session = '() => { throw new Error("session unavailable"); }' if session_error else f"() => {json.dumps(entries)}"
    return run_in_node(runner, f"""
    const {{ default: register }} = await import({json.dumps(str(runner))});
    const handlers = new Map();
    register({{ on: (event, handler) => handlers.set(event, handler), registerCommand: () => {{}} }});
    const ctx = {{ cwd: {json.dumps(None if cwd is None else str(cwd))} ?? process.cwd(), sessionManager: {{ getBranch: {session} }} }};
    const result = await handlers.get("tool_call")(
      {{ type: "tool_call", toolName: "bash", input: {{ command: {json.dumps(command)} }} }}, ctx,
    );
    process.stdout.write(JSON.stringify(result ?? null));
    """, env=env)


@pytest.mark.parametrize("body", [
    "raise SystemExit(1)",
    "import os, signal; os.kill(os.getpid(), signal.SIGTERM)",
    'print("{")',
    'print(\'{"hookSpecificOutput":{"permissionDecision":"deny"}}\')',
    'print(\'{"hookSpecificOutput":{"permissionDecision":"unknown"}}\')',
])
def test_gate_failures_and_invalid_responses_block_calls(isolated_runner, body):
    write_test_gate(isolated_runner, body)
    result = guarded_call(isolated_runner)
    assert result["block"] is True
    assert result["reason"]


def test_a_missing_gate_blocks_calls(isolated_runner):
    result = guarded_call(isolated_runner)
    assert result["block"] is True
    assert "gate.py" in result["reason"]


def test_a_gate_that_cannot_be_executed_blocks_calls(isolated_runner):
    script = write_test_gate(isolated_runner, "pass")
    script.chmod(0o644)
    result = guarded_call(isolated_runner)
    assert result["block"] is True
    assert "gate.py" in result["reason"]


def test_a_broken_hook_input_pipe_is_not_a_success(runner):
    result = run_in_node(runner, """
    const childProcess = await import("node:child_process");
    const { syncBuiltinESMExports } = await import("node:module");
    const { EventEmitter } = await import("node:events");
    const child = new EventEmitter();
    child.stdout = new EventEmitter();
    child.stderr = new EventEmitter();
    child.stdin = new EventEmitter();
    child.kill = () => {};
    child.stdin.end = () => queueMicrotask(() => {
      child.stdin.emit("error", new Error("input pipe closed"));
      child.emit("close", 0);
    });
    childProcess.default.spawn = () => child;
    syncBuiltinESMExports();
    const result = await spawnJson("synthetic-hook", [], {}, { timeoutMs: 1000 });
    process.stdout.write(JSON.stringify(result));
    """)
    assert result["code"] != 0
    assert "input pipe closed" in result["stderr"]


def test_a_gate_timeout_is_not_a_success(runner):
    result = run_in_node(runner, """
    const result = await spawnJson(process.execPath,
      ["-e", "setTimeout(() => {}, 60000)"], {}, { timeoutMs: 20 });
    process.stdout.write(JSON.stringify(result));
    """)
    assert result["code"] != 0
    assert "timed out" in result["stderr"]


@pytest.mark.parametrize("table", [None, "{", "{}",
    '{"pre_tool":[{}],"prompt_submit":[]}',
    '{"pre_tool":[{"id":"gate","kind":"gate","tools":[1],"script":"gate.py"}],"prompt_submit":[]}',
    '{"pre_tool":[{"id":"gate","kind":"gate","script":"gate.py"}],"prompt_submit":[]}',
])
def test_unavailable_hook_configuration_blocks_calls(isolated_runner, table):
    path = isolated_runner.parents[4] / emit_pi.HOOKS
    if table is None:
        path.unlink()
    else:
        path.write_text(table)
    result = guarded_call(isolated_runner)
    assert result["block"] is True
    assert "configuration" in result["reason"].lower()


@pytest.mark.parametrize("session_error", [False, True])
def test_missing_skill_evidence_blocks_calls(isolated_runner, tmp_path, session_error):
    table = isolated_runner.parents[4] / emit_pi.HOOKS
    config = json.loads(table.read_text())
    config["pre_tool"][0]["id"] = "git-skill-gate"
    table.write_text(json.dumps(config))
    write_test_gate(isolated_runner, "pass")
    env = None if session_error else {"TMPDIR": str(tmp_path / "missing")}
    result = guarded_call(isolated_runner, env=env, session_error=session_error)
    assert result["block"] is True
    assert result["reason"]


def test_a_missing_prompt_gate_stops_the_prompt(isolated_runner):
    result = run_in_node(isolated_runner, """
    const { default: register } = await import(""" + json.dumps(str(isolated_runner)) + """);
    const handlers = new Map();
    register({ on: (event, handler) => handlers.set(event, handler), registerCommand: () => {} });
    const notices = [];
    const ctx = { cwd: process.cwd(), ui: { notify: (message) => notices.push(message) } };
    const result = await handlers.get("input")({ text: "hello", source: "interactive" }, ctx);
    process.stdout.write(JSON.stringify({ result, notices }));
    """)
    assert result["result"] == {"action": "handled"}
    assert "gate.py" in result["notices"][0]


@pytest.mark.parametrize("body", ["pass", 'print(\'{"hookSpecificOutput":{"permissionDecision":"allow"}}\')'])
def test_a_successful_gate_still_allows_calls(isolated_runner, body):
    write_test_gate(isolated_runner, body)
    assert guarded_call(isolated_runner) is None


@pytest.fixture
def real_runner(isolated_runner):
    root = isolated_runner.parents[4]
    (root / emit_pi.HOOKS).write_text(json.dumps(TABLE))
    hooks = root / "hooks"
    hooks.rmdir()
    hooks.symlink_to(HOOKS, target_is_directory=True)
    return isolated_runner


def test_the_real_gate_table_allows_a_harmless_call(real_runner):
    assert guarded_call(real_runner, env={"RTK_ENABLE": ""}) is None


@pytest.fixture
def deliver_repo(tmp_path, monkeypatch):
    for name in os.environ:
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    for name, value in {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_TERMINAL_PROMPT": "0",
        "RTK_ENABLE": "",
    }.items():
        monkeypatch.setenv(name, value)
    repo = tmp_path / "repo"
    for args in (
        ["init", "-q", "-b", "feature/reylo-query-trial", str(repo)],
        ["-C", str(repo), "remote", "add", "origin", "git@github.com:example/project.git"],
        ["-C", str(repo), "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop"],
    ):
        subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return repo


@pytest.mark.parametrize("entries", [
    branch(['<skill name="deliver" location="x">deliver</skill>', "go"]),
    branch(['<skill name="pr" location="x">pr</skill>']),
], ids=["confirmed-deliver", "owning-pr"])
def test_the_real_pi_guard_allows_the_generated_https_push(real_runner, deliver_repo, entries):
    result = guarded_call(real_runner, command=HTTPS_PUSH, entries=entries, cwd=deliver_repo)
    assert result is None, result


@pytest.mark.parametrize("entries", [
    [],
    [{"message": {"role": "assistant", "content": [{"type": "text", "text": '<skill name="deliver">deliver</skill>'}]}}],
    branch(['<skill name="commit" location="x">commit</skill>', "go"]),
], ids=["outside-skill", "assistant-quoted-skill", "wrong-skill"])
def test_the_real_pi_guard_refuses_the_generated_https_push_without_authority(real_runner, deliver_repo, entries):
    result = guarded_call(real_runner, command=HTTPS_PUSH, entries=entries, cwd=deliver_repo)
    assert result is not None, "The HTTPS push was allowed without owning skill evidence"
    assert result["block"] is True
    assert "blocked" in result["reason"].lower()


@pytest.mark.parametrize("command", ["git push -u origin fix/x", HTTPS_PUSH], ids=["plain", "https"])
def test_the_real_pi_guard_requires_confirmation_before_a_deliver_push(real_runner, deliver_repo, command):
    entries = branch(['<skill name="deliver" location="x">deliver</skill>'])
    result = guarded_call(real_runner, command=command, entries=entries, cwd=deliver_repo)
    assert result is not None, "An unconfirmed Pi /deliver invocation authorized a push"
    assert result["block"] is True
    assert "blocked" in result["reason"].lower()


@pytest.mark.parametrize("session_error", [False, True], ids=["transcript-write-failure", "session-unavailable"])
def test_the_real_pi_guard_refuses_the_generated_https_push_when_evidence_is_unavailable(
    real_runner, deliver_repo, tmp_path, session_error,
):
    entries = branch(['<skill name="deliver" location="x">deliver</skill>', "go"])
    result = guarded_call(
        real_runner, command=HTTPS_PUSH, entries=entries, cwd=deliver_repo, session_error=session_error,
        env=None if session_error else {"TMPDIR": str(tmp_path / "missing")},
    )
    assert result is not None, "The HTTPS push was allowed without readable skill evidence"
    assert result["block"] is True
    expected_reason = "session unavailable" if session_error else "ENOENT"
    assert expected_reason in result["reason"]


@pytest.mark.parametrize("origin", [None, "git@elsewhere.invalid:example/project.git"])
def test_the_real_pi_guard_refuses_the_generated_https_push_without_matching_origin(real_runner, deliver_repo, origin):
    args = ["remote", "remove", "origin"] if origin is None else ["remote", "set-url", "origin", origin]
    subprocess.run(["git", "-C", str(deliver_repo), *args], check=True, capture_output=True, text=True)
    result = guarded_call(
        real_runner, command=HTTPS_PUSH, entries=branch(['<skill name="deliver">deliver</skill>', "go"]), cwd=deliver_repo,
    )
    assert result is not None, "The HTTPS push was allowed without a matching origin"
    assert result["block"] is True
    assert "blocked" in result["reason"].lower()


@pytest.mark.parametrize(("command", "reason"), [
    (HTTPS_PUSH.replace("feature/reylo-query-trial", "+feature/reylo-query-trial"), "force push"),
    (HTTPS_PUSH.replace("feature/reylo-query-trial", "main"), "push to main"),
    (HTTPS_PUSH.replace(" push -u", " -c core.hooksPath=/tmp/hooks push -u"), "core.hookspath"),
    (HTTPS_PUSH.replace("pushInsteadOf", "insteadOf"), "insteadof"),
    (HTTPS_PUSH.replace("url.https://github.com/", "url.https://elsewhere.invalid/"), "elsewhere.invalid"),
    (HTTPS_PUSH.replace("url.https://github.com/", "url.https://github.com/other-project/"), "other-project"),
], ids=["force", "main", "hookspath", "ordinary-insteadof", "host-redirect", "repository-redirect"])
def test_the_real_pi_guard_keeps_other_guards_on_the_generated_https_push(real_runner, deliver_repo, command, reason):
    result = guarded_call(
        real_runner, command=command, entries=branch(['<skill name="deliver">deliver</skill>', "go"]), cwd=deliver_repo,
    )
    assert result is not None, f"The HTTPS push bypassed the {reason} guard"
    assert result["block"] is True
    assert reason in result["reason"].lower()


@pytest.mark.parametrize(("is_error", "reinvoked", "allowed"), [
    (False, False, True),
    (True, False, False),
    (False, True, False),
], ids=["answered", "dismissed", "new-invocation"])
def test_pi_deliver_confirmation_uses_the_shared_transcript_logic(real_runner, deliver_repo, is_error, reinvoked, allowed):
    invocation = '<skill name="deliver" location="x">deliver</skill>'
    entries = branch([invocation]) + [
        {"message": {"role": "assistant", "content": [
            {"type": "toolCall", "id": "ask-deliver", "name": "ask_user", "arguments": {}},
        ]}},
        {"message": {
            "role": "toolResult", "toolCallId": "ask-deliver", "toolName": "ask_user", "isError": is_error,
            "content": [{"type": "text", "text": "Go"}],
        }},
    ]
    if reinvoked:
        entries += branch([invocation])
    result = guarded_call(real_runner, command=HTTPS_PUSH, entries=entries, cwd=deliver_repo)
    if allowed:
        assert result is None, result
    else:
        assert result is not None, "The shared confirmation gate was bypassed"
        assert result["block"] is True


def write_ask_gate(runner):
    write_test_gate(runner, 'print(\'{"hookSpecificOutput":{"permissionDecision":"ask","permissionDecisionReason":"cloud write"}}\')')


def asked_call(runner, has_ui, answer=False):
    return run_in_node(runner, f"""
    const {{ default: register }} = await import({json.dumps(str(runner))});
    const handlers = new Map();
    register({{ on: (event, handler) => handlers.set(event, handler), registerCommand: () => {{}} }});
    const asked = [];
    const ctx = {{
      cwd: process.cwd(), hasUI: {json.dumps(has_ui)},
      sessionManager: {{ getBranch: () => [] }},
      ui: {{ confirm: async (title, body) => {{ asked.push(body); return {json.dumps(answer)}; }} }},
    }};
    const result = await handlers.get("tool_call")(
      {{ type: "tool_call", toolName: "bash", input: {{ command: "gcloud run deploy" }} }}, ctx,
    );
    process.stdout.write(JSON.stringify({{ result: result ?? null, asked }}));
    """)


def test_an_approved_ask_runs(isolated_runner):
    write_ask_gate(isolated_runner)
    outcome = asked_call(isolated_runner, has_ui=True, answer=True)
    assert outcome["result"] is None
    assert "gcloud run deploy" in outcome["asked"][0] and "cloud write" in outcome["asked"][0]


def test_a_declined_ask_is_refused(isolated_runner):
    write_ask_gate(isolated_runner)
    outcome = asked_call(isolated_runner, has_ui=True, answer=False)
    assert outcome["result"]["block"] is True
    assert "Declined" in outcome["result"]["reason"]


def test_an_ask_with_nobody_to_answer_is_refused_unasked(isolated_runner):
    write_ask_gate(isolated_runner)
    outcome = asked_call(isolated_runner, has_ui=False)
    assert outcome["result"]["block"] is True
    assert outcome["asked"] == []


SKILL_FILE = "/skills/deliver/SKILL.md"


def transcript_events(runner, entries, listed):
    """The JSONL writeTranscript produces once before_agent_start has listed `listed` skills."""
    return run_in_node(runner, f"""
    const {{ default: register }} = await import({json.dumps(str(runner))});
    const handlers = new Map();
    register({{ on: (event, handler) => handlers.set(event, handler), registerCommand: () => {{}} }});
    await handlers.get("before_agent_start")({{ systemPromptOptions: {{ skills: {json.dumps(listed)} }} }},
      {{ sessionManager: {{ getBranch: () => [] }} }});
    const {{ readFileSync }} = await import("node:fs");
    const path = await writeTranscript({{ cwd: "/", sessionManager: {{ getBranch: () => {json.dumps(entries)} }} }});
    process.stdout.write(JSON.stringify(readFileSync(path, "utf8").trim().split("\\n").map((line) => JSON.parse(line))));
    """)


def read_call(path):
    return {"message": {"role": "assistant", "content": [
        {"type": "toolCall", "id": "r1", "name": "read", "arguments": {"path": path}},
    ]}}


def test_the_model_loading_a_listed_skill_is_logged_as_a_skill_call(runner):
    """pi's model loads a skill by reading the SKILL.md its prompt lists; Claude logs a Skill call,
    which is what lets git-skill-gate see a model-started /deliver."""
    events = transcript_events(runner, [read_call(SKILL_FILE)], [{"name": "deliver", "filePath": SKILL_FILE}])
    assert events[-1]["message"]["content"] == [
        {"type": "tool_use", "name": "Skill", "id": "r1", "input": {"skill": "deliver"}},
    ]


def test_reading_an_unlisted_skill_file_is_just_a_read(runner):
    """Editing the catalog's own SKILL.md is not invoking that skill."""
    events = transcript_events(runner, [read_call("/catalog/skills/deliver/SKILL.md")], [{"name": "deliver", "filePath": SKILL_FILE}])
    assert events[-1]["message"]["content"] == []


def test_the_gate_sees_a_model_started_deliver_once_a_human_answers(real_runner):
    """The hook's own deliver_confirmed, run on the transcript pi writes."""
    loader = importlib.machinery.SourceFileLoader("git_skill_gate", str(HOOKS / "git-skill-gate.sh"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    entries = [
        {"message": {"role": "user", "content": "ship it"}},
        read_call(SKILL_FILE),
        {"message": {"role": "user", "content": "yes, go"}},
    ]
    events = transcript_events(real_runner, entries, [{"name": "deliver", "filePath": SKILL_FILE}])
    assert module.deliver_confirmed(events) is True
    assert module.deliver_confirmed(events[:-1]) is False


def session_runner(runner, table):
    root = runner.parents[4]
    (root / emit_pi.HOOKS).write_text(json.dumps({"pre_tool": [], **table}))
    return runner


def run_handlers(runner, body, api="{}"):
    return run_in_node(runner, f"""
    const {{ default: register }} = await import({json.dumps(str(runner))});
    const handlers = new Map();
    const commands = new Map();
    register({{
      on: (event, handler) => handlers.set(event, handler),
      registerCommand: (name, command) => commands.set(name, command.handler),
      ...{api},
    }});
    const notices = [];
    const theme = {{ fg: (_c, text) => text, bold: (text) => text }};
    const ui = {{ notify: (message, level) => notices.push([message, level]), setStatus: () => {{}}, theme }};
    {body}
    """)


def test_a_session_start_command_runs_in_the_session_directory(isolated_runner, tmp_path):
    marker = tmp_path / "ran"
    session_runner(isolated_runner, {"session_start": [
        {"id": "probe", "kind": "gate", "command": f"pwd > {marker}", "timeout": 5},
    ]})
    run_handlers(isolated_runner, f"""
    await handlers.get("session_start")({{ reason: "startup" }}, {{ cwd: {json.dumps(str(tmp_path))}, ui, sessionManager: {{ getSessionId: () => "s1" }} }});
    process.stdout.write(JSON.stringify(notices));
    """)
    assert Path(marker.read_text().strip()).resolve() == tmp_path.resolve()


def test_a_failing_session_hook_is_shown_and_never_stops_the_session(isolated_runner, tmp_path):
    session_runner(isolated_runner, {"session_start": [
        {"id": "probe", "kind": "gate", "command": "echo broken >&2; exit 1", "timeout": 5},
    ]})
    notices = run_handlers(isolated_runner, f"""
    const result = await handlers.get("session_start")({{ reason: "startup" }}, {{ cwd: {json.dumps(str(tmp_path))}, ui, sessionManager: {{ getSessionId: () => "s1" }} }});
    process.stdout.write(JSON.stringify(notices));
    """)
    assert notices and notices[0][1] == "warning" and "broken" in notices[0][0]


def stop_notices(runner, entries, aborted=False):
    return run_handlers(runner, f"""
    await handlers.get("agent_settled")({{ aborted: {json.dumps(aborted)} }}, {{
      cwd: "/", ui, sessionManager: {{ getBranch: () => {json.dumps(entries)}, getSessionId: () => "s1" }},
    }});
    process.stdout.write(JSON.stringify(notices));
    """)


@pytest.fixture
def recap_runner(real_runner):
    root = real_runner.parents[4]
    (root / emit_pi.HOOKS).write_text(json.dumps({"pre_tool": [], "stop": TABLE["stop"]}))
    return real_runner


def test_skill_recap_names_the_skills_this_turn_ran(recap_runner):
    entries = [
        {"message": {"role": "user", "content": '<skill name="commit">old</skill>'}},
        {"message": {"role": "user", "content": '<skill name="deliver" location="x">go</skill>'}},
        {"message": {"role": "assistant", "content": [{"type": "text", "text": "done"}]}},
    ]
    notices = stop_notices(recap_runner, entries)
    assert len(notices) == 1 and notices[0][0].endswith("deliver")


def test_an_interrupted_turn_has_no_recap(recap_runner):
    entries = [{"message": {"role": "user", "content": '<skill name="deliver">go</skill>'}}]
    assert stop_notices(recap_runner, entries, aborted=True) == []


def test_a_prompt_hooks_context_reaches_the_next_run(isolated_runner):
    write_test_gate(isolated_runner, 'print(\'{"systemMessage":"for you","hookSpecificOutput":{"additionalContext":"for the model"}}\')')
    outcome = run_handlers(isolated_runner, """
    const ctx = { cwd: process.cwd(), ui, sessionManager: { getSessionId: () => "s1", getBranch: () => [] } };
    const input = await handlers.get("input")({ text: "hello", source: "interactive" }, ctx);
    const first = await handlers.get("before_agent_start")({ systemPromptOptions: { skills: [] } }, ctx);
    const second = await handlers.get("before_agent_start")({ systemPromptOptions: { skills: [] } }, ctx);
    process.stdout.write(JSON.stringify({ input: input ?? null, first, second: second ?? null, notices }));
    """)
    assert outcome["input"] is None
    assert outcome["notices"] == [["for you", "info"]]
    assert outcome["first"]["message"]["content"] == "for the model"
    assert outcome["first"]["message"]["display"] is False
    assert outcome["second"] is None


def test_the_context_percentage_is_published_where_the_nudge_reads_it(isolated_runner, tmp_path):
    write_test_gate(isolated_runner, "pass")
    run_handlers(isolated_runner, """
    const ctx = { cwd: process.cwd(), ui, getContextUsage: () => ({ percent: 41.6 }), sessionManager: { getSessionId: () => "s-1" } };
    await handlers.get("input")({ text: "hello", source: "interactive" }, ctx);
    process.stdout.write("null");
    """.replace("process.stdout", "process.stdout"))
    published = Path(tempfile.gettempdir()) / "claude-context-s-1.json"
    assert json.loads(published.read_text()) == {"pct": 42}


@pytest.fixture
def teammate_product(tmp_path):
    root = tmp_path / "product"
    repo = root / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    store = root / ".teammate"
    store.mkdir()
    (store / "PROFILE.md").write_text("# Product\n")
    return repo, store


def teammate_run(runner, cwd, body):
    session_runner(runner, {})
    return run_handlers(runner, f"""
    const skill = '/skills/teammate/SKILL.md';
    const invocation = `<skill name="teammate" location="${{skill}}">\\nTeammate instructions\\n</skill>`;
    const entries = [];
    const prompts = [];
    let answer = true;
    let idle = true;
    let aborted = false;
    const toolSource = new Map(["read", "ls", "grep", "find", "write", "edit"].map(name => [name, {{
      source: "builtin", path: `builtin:${{name}}`,
    }}]));
    const ctx = {{ cwd: {json.dumps(str(cwd))}, hasUI: true, model: {{ provider: "anthropic" }},
      isIdle: () => idle, abort: () => {{ aborted = true; }},
      sessionManager: {{ getBranch: () => entries }},
      ui: {{ ...ui, confirm: async (title, body) => {{ prompts.push([title, body]); return answer; }} }} }};
    const user = (content) => entries.push({{ type: "message", message: {{ role: "user", content }} }});
    const call = (toolName, input, parentToolCallId) => handlers.get("tool_call")(
      {{ type: "tool_call", toolName, input, parentToolCallId }}, ctx).then(result => result ?? null);
    const start = (prompt) => handlers.get("before_agent_start")({{ messageType: "user", prompt }}, ctx);
    const write = (path, content = "Verified finding") => call("write", {{ path, content }});
    const report = (result) => process.stdout.write(JSON.stringify({{ result, prompts, notices }}));
    {body}
    """, api="""{
      appendEntry: (customType, data) => entries.push({ type: "custom", customType, data }),
      getCommands: () => [{ name: "skill:teammate", source: "skill", sourceInfo: { path: skill } }],
      getAllTools: () => Array.from(toolSource, ([name, sourceInfo]) => ({ name, sourceInfo })),
    }""")


def test_teammate_activation_survives_followups_until_explicit_idle_exit(isolated_runner, teammate_product):
    repo, _ = teammate_product
    result = teammate_run(isolated_runner, repo, """
    const normal = await write("outside.md");
    entries.push({ type: "message", message: { role: "assistant", content: invocation } });
    user(`What does this example mean? ${invocation}`);
    const quoted = await write("outside.md");
    user(invocation);
    for (let i = 0; i < 32; i++) user("follow-up");
    idle = false;
    await commands.get("teammate-exit")("", ctx);
    const active = await write("outside.md");
    idle = true;
    await commands.get("teammate-exit")("", ctx);
    const exited = await write("outside.md");
    user(invocation);
    report({ normal, quoted, active, exited, reentered: await write("outside.md") });
    """)
    states = result["result"]
    assert states["normal"] is states["quoted"] is states["exited"] is None
    assert states["active"]["block"] and states["reentered"]["block"]
    assert not result["prompts"]


def test_teammate_confirms_each_exact_note_write_and_edit(isolated_runner, teammate_product):
    repo, store = teammate_product
    note = store / "note.md"
    note.write_text("old")
    result = teammate_run(isolated_runner, repo, """
    user(invocation);
    const input = { path: "../.teammate/topics/new.md", content: "Verified finding" };
    const approved = await call("write", input);
    const editInput = { path: "../.teammate/note.md", edits: [{ oldText: "old", newText: "new" }] };
    const edit = await call("edit", editInput);
    const { createWriteTool, createEditTool } = await import("@earendil-works/pi-coding-agent");
    if (!approved) await createWriteTool(ctx.cwd).execute("test-write", input);
    if (!edit) await createEditTool(ctx.cwd).execute("test-edit", editInput);
    answer = false;
    const refused = await write("../.teammate/topics/new.md");
    report({ approved, edit, refused, path: input.path });
    """)
    saved = result["result"]
    assert saved["approved"] is saved["edit"] is None
    assert saved["path"] == str(store.resolve() / "topics/new.md")
    assert saved["refused"]["block"] is True
    assert len(result["prompts"]) == 3
    assert str(store.resolve() / "topics/new.md") in result["prompts"][0][1]
    assert "Verified finding" in result["prompts"][0][1]
    assert '"old"' in result["prompts"][1][1] and '"new"' in result["prompts"][1][1]
    assert (store / "topics/new.md").read_text() == "Verified finding"
    assert note.read_text() == "new"


def test_teammate_uses_the_main_checkouts_store_from_a_linked_worktree(isolated_runner, teammate_product):
    repo, store = teammate_product
    worktree = repo.parent.parent / "linked"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--orphan", str(worktree)], check=True)
    store_path = json.dumps(str(store.resolve() / "note.md"))
    result = teammate_run(isolated_runner, worktree, f"""
    user(invocation);
    report(await write({store_path}));
    """)
    assert result["result"] is None
    assert len(result["prompts"]) == 1
    assert str(store.resolve()) in result["prompts"][0][1]


def test_teammate_rechecks_a_note_path_after_approval(isolated_runner, teammate_product):
    repo, _ = teammate_product
    result = teammate_run(isolated_runner, repo, """
    user(invocation);
    ctx.ui.confirm = async () => {
      const { symlinkSync } = await import("node:fs");
      symlinkSync(ctx.cwd, `${ctx.cwd}/../.teammate/topics`);
      return true;
    };
    report(await write("../.teammate/topics/note.md"));
    """)
    assert result["result"]["block"] is True
    assert not (repo / "note.md").exists()


def test_teammate_requires_verifiable_mode_store_and_confirmation(isolated_runner, teammate_product):
    repo, store = teammate_product
    result = teammate_run(isolated_runner, repo, """
    const getBranch = ctx.sessionManager.getBranch;
    ctx.sessionManager.getBranch = () => { throw new Error("branch unavailable"); };
    const unknownBranch = await write("../.teammate/note.md");
    ctx.sessionManager.getBranch = getBranch;
    user('/skill:teammate save');
    const unexpanded = await write("../.teammate/note.md");
    user(invocation);
    ctx.hasUI = false;
    const headless = await write("../.teammate/note.md");
    ctx.hasUI = true;
    answer = "yes";
    const malformed = await write("../.teammate/note.md");
    ctx.ui.confirm = async () => { throw new Error("confirmation unavailable"); };
    const unavailable = await write("../.teammate/note.md");
    const { unlinkSync } = await import("node:fs");
    unlinkSync(`${ctx.cwd}/../.teammate/PROFILE.md`);
    const missingStore = await write("../.teammate/note.md");
    report([unknownBranch, unexpanded, headless, malformed, unavailable, missingStore]);
    """)
    assert all(item and item["block"] for item in result["result"])
    assert len(result["prompts"]) == 1
    assert not (store / "note.md").exists()


def test_teammate_refuses_other_stores_and_indirect_paths(isolated_runner, teammate_product):
    repo, store = teammate_product
    (repo / ".teammate").mkdir()
    outside = repo / "outside.md"
    outside.write_text("untouched")
    (store / "link.md").symlink_to(outside)
    (store / "subdir").symlink_to(repo, target_is_directory=True)
    os.link(outside, store / "hard.md")
    result = teammate_run(isolated_runner, repo, """
    user(invocation);
    const paths = ["outside.md", ".teammate/other.md", "../.teammate-copy/note.md",
      "../.teammate/../note.md", "../.teammate/link.md", "../.teammate/subdir/new.md",
      "../.teammate/hard.md", "../.teammate/evals/answers.md"];
    const calls = [];
    for (const path of paths) calls.push(await write(path));
    report(calls);
    """)
    assert all(item and item["block"] for item in result["result"])
    assert not result["prompts"]


def test_teammate_does_not_follow_a_symlinked_profile(isolated_runner, teammate_product):
    repo, store = teammate_product
    nearer = repo / ".teammate"
    nearer.mkdir()
    (nearer / "PROFILE.md").symlink_to(store / "PROFILE.md")
    result = teammate_run(isolated_runner, repo, """
    user(invocation);
    report(await write("../.teammate/note.md"));
    """)
    assert result["result"]["block"] is True
    assert not result["prompts"]


def test_teammate_alternate_tool_routes_cannot_write(isolated_runner, teammate_product):
    repo, _ = teammate_product
    result = teammate_run(isolated_runner, repo, """
    user(invocation);
    const routes = ["bash", "Agent", "SubagentWorkflow", "codemode", "tool_search", "mcp__test__save", "pi__write"];
    const calls = [];
    for (const tool of routes) calls.push(await call(tool, { path: "../.teammate/note.md" }));
    calls.push(await call("write", { path: "../.teammate/note.md", content: "nested" }, "parent"));
    const shell = await handlers.get("user_bash")({ command: "echo harmless" }, ctx);
    const read = await call("read", { path: "outside.md" });
    toolSource.set("write", { source: "local", path: "/custom/write.ts" });
    toolSource.set("read", { source: "local", path: "/custom/read.ts" });
    calls.push(await write("../.teammate/note.md"), await call("read", { path: "outside.md" }));
    report({ calls, shell, read });
    """)
    assert all(item and item["block"] for item in result["result"]["calls"])
    assert result["result"]["shell"]["result"]["exitCode"] != 0
    assert result["result"]["read"] is None
    assert not result["prompts"]


def test_teammate_stops_a_cursor_run_before_native_tools_are_reachable(isolated_runner, teammate_product):
    repo, _ = teammate_product
    result = teammate_run(isolated_runner, repo, """
    ctx.model.provider = "cursor";
    await start("ordinary conversation");
    const normal = aborted;
    await start(invocation);
    const activation = aborted;
    aborted = false;
    user(invocation);
    await start("follow-up");
    const followUp = aborted;
    aborted = false;
    await handlers.get("context")({ messages: [] }, ctx);
    const midRun = aborted;
    const compact = await handlers.get("session_before_compact")({}, ctx);
    const tree = await handlers.get("session_before_tree")({ preparation: { userWantsSummary: true } }, ctx);
    const queued = await handlers.get("input")({ text: "/skill:teammate save", streamingBehavior: "steer" }, ctx);
    report({ normal, activation, followUp, midRun, compact, tree, queued });
    """)
    assert result["result"] == {
        "normal": False, "activation": True, "followUp": True, "midRun": True,
        "compact": {"cancel": True}, "tree": {"cancel": True}, "queued": {"action": "handled"},
    }

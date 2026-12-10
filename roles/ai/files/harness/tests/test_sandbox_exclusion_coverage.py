"""Claude commands stay sandboxed even when a skill or command permission allows them, except the
executables the shared policy exempts in every harness."""

import fnmatch
import re

import pytest
from harnessgen import emit_claude, emit_pi, manifest

POLICY = manifest.load()
CLAUDE_RULE_RE = re.compile(r"^Bash\((.*)\)$")


def test_no_claude_command_bypasses_the_sandbox():
    sandbox = POLICY.adapter("claude")["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    assert "excludedCommands" not in sandbox, "exemptions belong in policy/sandbox.toml, shared with Pi"


def test_both_harnesses_exempt_the_same_commands():
    claude = emit_claude.sandbox(POLICY.sandbox, POLICY.adapter("claude")["sandbox"])
    assert claude["excludedCommands"] == emit_pi.sandbox(POLICY)["excludedCommands"]
    assert claude["excludedCommands"] == ["gcloud *", "bq *", "cf *", "wrangler *", "work-worktree *", "docker compose *"]


def test_codex_exempts_only_commands_the_other_harnesses_exempt():
    assert set(POLICY.sandbox["codex_excluded_commands"]) <= set(POLICY.sandbox["excluded_commands"])


@pytest.mark.parametrize("probe", [
    f"{launcher}~/.claude/skills/{skill}/scripts/apply.py plan.json"
    for skill in ("commit", "pr", "deliver")
    for launcher in ("python3 ", "python ", "bash ", "")
])
def test_every_spelling_of_a_skill_script_reaches_git_skill_gate_under_claude(probe):
    hook = next(h for h in POLICY.hooks_for("claude") if h["id"] == "git-skill-gate")
    rules = [CLAUDE_RULE_RE.match(rule).group(1) for rule in hook.get("claude_if", [])]
    assert not rules or any(fnmatch.fnmatchcase(probe, rule) for rule in rules)

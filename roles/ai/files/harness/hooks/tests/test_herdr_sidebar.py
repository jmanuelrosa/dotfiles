"""The herdr sidebar reporter: which tokens reach herdr, and how rarely.

herdr-sidebar.sh runs on every Claude turn through the status line and on Claude's
PermissionRequest, Notification and Stop hooks, so the two failures that matter are a herdr
spawn on every turn and a token that silently stops being reported. A fake `herdr` on PATH
records every call, which is what each test asserts against.
"""

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[2]
HOOK = HARNESS / "hooks" / "herdr-sidebar.sh"
STATUSLINE = HARNESS / "adapters" / "claude" / "statusline.sh"
VOCAB = json.loads((HARNESS / "statusline.json").read_text())
HERDR = VOCAB["herdr"]
TOKENS = HERDR["tokens"]
PANE = "w1:p1"
WORKSPACE = "w1"


def branch(name):
    return f"{TOKENS['branch']}={HERDR['branchGlyph']} {name}"

FAKE = f"""#!{sys.executable}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
reply = os.environ.get("FAKE_GH_REPLY")
if os.path.basename(sys.argv[0]) == "gh" and reply:
    print(reply)
"""


def load_module():
    loader = importlib.machinery.SourceFileLoader("herdr_sidebar_under_test", str(HOOK))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True,
    )


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("herdr", "gh"):
        fake = bin_dir / name
        fake.write_text(FAKE)
        fake.chmod(0o755)
    socket = tmp_path / "herdr.sock"
    socket.write_text("")
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    base = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "XDG_CACHE_HOME"))}
    base.update(
        PATH=f"{bin_dir}{os.pathsep}{base.get('PATH', '')}",
        XDG_CACHE_HOME=str(tmp_path / "cache"),
        FAKE_LOG=str(tmp_path / "calls.log"),
        HERDR_ENV="1",
        HERDR_PANE_ID=PANE,
        HERDR_WORKSPACE_ID=WORKSPACE,
        HERDR_SOCKET_PATH=str(socket),
    )
    return {"env": base, "repo": repo, "socket": socket, "log": tmp_path / "calls.log", "tmp": tmp_path}


def calls(env, program="herdr"):
    log = env["log"]
    lines = log.read_text().splitlines() if log.exists() else []
    return [call[1:] for call in map(json.loads, lines) if call[0] == program]


def statusline(env, cwd=None, pct=None, inside=True, rate_limits=None, session_id=None):
    environ = dict(env["env"])
    if not inside:
        environ = {k: v for k, v in environ.items() if not k.startswith("HERDR_")}
    payload = {"workspace": {"current_dir": str(cwd or env["repo"])}, "session_id": session_id}
    if pct is not None:
        payload["context_window"] = {"used_percentage": pct, "context_window_size": 200_000}
    if rate_limits is not None:
        payload["rate_limits"] = rate_limits
    done = subprocess.run(
        [sys.executable, str(STATUSLINE)], input=json.dumps(payload),
        capture_output=True, text=True, env=environ, check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def hook(env, payload):
    done = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload),
        capture_output=True, text=True, env=env["env"], check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == "", "a PermissionRequest hook's stdout is read as a decision"


def pane_tokens(env):
    return [call for call in calls(env) if call[:3] == ["pane", "report-metadata", PANE] and "--token" in call]


def test_the_branch_is_reported_once_per_branch(env):
    statusline(env)
    statusline(env)
    assert pane_tokens(env) == [
        ["pane", "report-metadata", PANE, "--source", HERDR["source"], "--token", branch("main")],
    ]


def test_a_new_branch_is_reported_again(env):
    statusline(env)
    git(env["repo"], "switch", "-q", "-c", "fix/other")
    statusline(env)
    assert [call[-1] for call in pane_tokens(env)] == [branch("main"), branch("fix/other")]


def test_a_restarted_herdr_server_gets_its_tokens_again(env):
    statusline(env)
    # Created beside the old one before replacing it, so the new socket cannot reuse its inode.
    replacement = env["socket"].with_name("herdr.sock.new")
    replacement.write_text("")
    replacement.replace(env["socket"])
    statusline(env)
    assert len(pane_tokens(env)) == 2


def test_nothing_is_reported_outside_herdr(env):
    statusline(env, inside=False, pct=50)
    assert calls(env) == []


def test_a_linked_worktree_leaves_the_branch_to_its_workspace_label(env):
    linked = env["tmp"] / "linked"
    git(env["repo"], "worktree", "add", "-q", "-b", "feature/PROJ-7-linked", str(linked))
    statusline(env, cwd=linked)
    assert not any(f"{TOKENS['branch']}=" in arg for call in calls(env) for arg in call)
    # The ticket proves the worktree's branch was read, so the missing branch is a decision.
    assert any(f"{TOKENS['ticket']}=PROJ-7" in call for call in calls(env))


def test_context_is_reported_per_step_and_handoff_past_the_threshold(env):
    step, handoff = HERDR["contextStepPct"], VOCAB["handoffPct"]
    below = handoff - step
    statusline(env, pct=below)
    statusline(env, pct=below + 1)
    statusline(env, pct=handoff + 1)
    reported = [arg for call in pane_tokens(env) for arg in call if arg.startswith(f"{TOKENS['context']}=")]
    assert reported == [f"{TOKENS['context']}={below // step * step}%", f"{TOKENS['context']}={(handoff + 1) // step * step}%"]
    assert f"{TOKENS['handoff']}={VOCAB['labels']['handoff']}" in pane_tokens(env)[-1]


def test_a_ticket_branch_reports_its_key_and_recorded_title(env):
    branch = "feature/PROJ-42-sidebar"
    git(env["repo"], "switch", "-q", "-c", branch)
    git(env["repo"], "config", f"branch.{branch}.description", "Make the sidebar useful")
    statusline(env)
    workspace = [call for call in calls(env) if call[:3] == ["workspace", "report-metadata", WORKSPACE]]
    assert workspace == [
        ["workspace", "report-metadata", WORKSPACE, "--source", HERDR["source"], "--token", f"{TOKENS['ticket']}=PROJ-42 Make the sidebar useful"],
    ]


def work_worktree(env, name):
    worktree = env["repo"] / ".worktrees" / name
    git(env["repo"], "worktree", "add", "-q", "-b", f"chore/{name}", str(worktree))
    return worktree


def test_a_work_worktree_reports_its_private_ticket_and_heading_title(env):
    tickets = env["tmp"] / "root" / "cross-org" / "tickets" / "T-044-active-partner"
    tickets.mkdir(parents=True)
    (tickets / "ticket.md").write_text("---\nid: T-044\n---\n\n# T-044: Refusal reads correctly\n")
    env["env"]["WORK_ROOT"] = str(env["tmp"] / "root")
    expected = "cross-org T-044 Refusal reads correctly"
    out = statusline(env, cwd=work_worktree(env, "cross-org-t-044"))
    workspace = [call for call in calls(env) if call[:3] == ["workspace", "report-metadata", WORKSPACE]]
    assert workspace == [
        ["workspace", "report-metadata", WORKSPACE, "--source", HERDR["source"], "--token", f"{TOKENS['ticket']}={expected}"],
    ]
    assert expected in out, "the status line names the ticket its worktree builds"


def test_a_review_round_worktree_without_a_work_root_reports_the_id_alone(env):
    module = load_module()
    worktree = work_worktree(env, "cross-org-t-039-r1")
    assert module.work_ticket_text(str(worktree / "src")) == "cross-org T-039 R1"
    assert module.work_ticket_text(str(env["repo"])) == ""


def test_the_pr_poll_reports_a_summary_with_a_ttl(env):
    git(env["repo"], "remote", "add", "origin", "https://github.com/acme/app.git")
    env["env"]["FAKE_GH_REPLY"] = json.dumps({
        "number": 7, "state": "OPEN", "reviewDecision": "APPROVED",
        "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}],
    })
    statusline(env)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not any("--ttl-ms" in call for call in calls(env)):
        time.sleep(0.1)
    expected = f"{TOKENS['pr']}=#7 {HERDR['prGlyphs']['pass']} {HERDR['prLabels']['APPROVED']}"
    reported = [call for call in calls(env) if "--ttl-ms" in call]
    assert reported and expected in reported[0]
    assert reported[0][reported[0].index("--ttl-ms") + 1] == str(HERDR["prTtlSeconds"] * 1000)
    out = statusline(env)
    time.sleep(0.5)
    assert len(calls(env, "gh")) == 1, "a second turn inside the refresh window must not poll again"
    assert f"#7 {HERDR['prGlyphs']['pass']}" in out, "the status line shows the polled PR without polling"


def wait_for_polls(env, count):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and sum("--ttl-ms" in call for call in calls(env)) < count:
        time.sleep(0.1)
    assert sum("--ttl-ms" in call for call in calls(env)) == count


def test_each_repository_and_branch_keeps_its_own_pr_in_one_workspace(env):
    """Panes of one workspace on other branches, or other repos on the same branch, never trade PRs."""
    def reply(number):
        env["env"]["FAKE_GH_REPLY"] = json.dumps({"number": number, "state": "OPEN", "reviewDecision": "", "statusCheckRollup": []})

    api, worktree, web = env["repo"], env["tmp"] / "api-wt", env["tmp"] / "web"
    git(api, "remote", "add", "origin", "https://github.com/acme/api.git")
    git(api, "switch", "-q", "-c", "feature/bounce")
    git(api, "worktree", "add", "-q", "-b", "fix/headers", str(worktree))
    git(env["tmp"], "init", "-q", "-b", "feature/bounce", str(web))
    git(web, "commit", "-q", "--allow-empty", "-m", "init")
    git(web, "remote", "add", "origin", "https://github.com/acme/web.git")
    for polls, (cwd, number) in enumerate([(api, 7), (worktree, 8), (web, 9)], start=1):
        reply(number)
        statusline(env, cwd=cwd)
        wait_for_polls(env, polls)
    shown = {cwd: statusline(env, cwd=cwd) for cwd in (api, worktree, web)}
    time.sleep(0.5)
    assert len(calls(env, "gh")) == 3, "a pane on another branch must not restart this branch's poll"
    for cwd, number in [(api, 7), (worktree, 8), (web, 9)]:
        assert re.findall(r"#(\d+)", shown[cwd]) == [str(number)], cwd
    workspace_pr = [call for call in calls(env) if "--ttl-ms" in call][-1]
    assert f"{TOKENS['pr']}={HERDR['prSeparator'].join(['#7', '#8', '#9'])}" in workspace_pr, "the sidebar shows every pane's PR"


def test_claude_last_prompt_follows_the_session_and_not_the_turn_end(env):
    env["env"]["TZ"] = "UTC"
    label = VOCAB["labels"]["lastPrompt"]
    session_id = "session-with-prompt"
    token = TOKENS["lastPrompt"]

    hook(env, {"hook_event_name": "UserPromptSubmit", "session_id": session_id, "prompt": "not stored"})
    stamp = pane_tokens(env)[-1][-1].removeprefix(f"{token}=")
    assert stamp.startswith(f"{label} ")
    assert stamp in statusline(env, session_id=session_id)
    hook(env, {"hook_event_name": "Stop", "session_id": session_id})
    assert stamp in statusline(env, session_id=session_id)

    hook(env, {"hook_event_name": "SessionStart", "session_id": "new-session", "source": "clear"})
    assert calls(env)[-1][-2:] == ["--clear-token", token]
    assert label not in statusline(env, session_id="new-session")

    hook(env, {"hook_event_name": "SessionStart", "session_id": session_id, "source": "resume"})
    assert pane_tokens(env)[-1][-1] == f"{token}={stamp}"
    hook(env, {"hook_event_name": "SessionEnd", "session_id": session_id, "reason": "exit"})
    assert calls(env)[-1][-2:] == ["--clear-token", token]
    assert all("not stored" not in file.read_text() for file in (env["tmp"] / "cache").rglob("*.json"))


def test_pi_report_sets_and_clears_the_last_prompt(env):
    token = TOKENS["lastPrompt"]
    stamp = f"{VOCAB['labels']['lastPrompt']} 2026-04-15 17:20"
    for args in (["--last-prompt", stamp], ["--last-prompt", ""]):
        subprocess.run(
            [sys.executable, str(HOOK), "report", "--cwd", str(env["repo"]), *args],
            env=env["env"], check=True, capture_output=True,
        )
    assert f"{token}={stamp}" in pane_tokens(env)[0]
    assert calls(env)[-1][-2:] == ["--clear-token", token]


def test_a_permission_prompt_names_the_tool_and_stop_clears_it_once(env):
    hook(env, {"hook_event_name": "PermissionRequest", "tool_name": "Bash"})
    hook(env, {"hook_event_name": "Stop"})
    hook(env, {"hook_event_name": "Stop"})
    label = f"blocked={HERDR['waiting']['prefix']}: Bash"
    assert [call[-1] for call in calls(env)] == [label, "--clear-state-labels"]


def test_a_question_reads_as_waiting_for_input_and_other_notifications_do_nothing(env):
    hook(env, {"hook_event_name": "Notification", "notification_type": "idle_prompt"})
    hook(env, {"hook_event_name": "Notification", "notification_type": "permission_prompt"})
    hook(env, {"hook_event_name": "Notification", "notification_type": "elicitation_dialog"})
    assert [call[-1] for call in calls(env)] == [f"blocked={HERDR['waiting']['prefix']}: {HERDR['waiting']['input']}"]


def test_usage_shows_live_windows_and_drops_a_reset_one(env, monkeypatch):
    for name, value in env["env"].items():
        monkeypatch.setenv(name, value)
    module = load_module()
    now = time.time()
    module.record_usage({
        "five_hour": {"used_percentage": 9.4, "resets_at": now + 600},
        "seven_day": {"used_percentage": 1, "resets_at": now - 1},
    })
    assert module.usage_text(now) == "usage 5h 9%"
    assert module.usage_text(now + 601) == ""


@pytest.mark.parametrize(("data", "expected"), [
    ({"number": 3, "state": "OPEN", "reviewDecision": "CHANGES_REQUESTED",
      "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}, {"state": "FAILURE"}]},
     ["#3", "fail", "CHANGES_REQUESTED"]),
    ({"number": 4, "state": "OPEN", "reviewDecision": "REVIEW_REQUIRED",
      "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": ""}]},
     ["#4", "pending", "REVIEW_REQUIRED"]),
    ({"number": 5, "state": "MERGED", "statusCheckRollup": []}, ["#5", "MERGED"]),
    ({"number": 6, "state": "OPEN", "reviewDecision": "", "statusCheckRollup": []}, ["#6"]),
])
def test_github_summaries(data, expected):
    words = {**HERDR["prGlyphs"], **HERDR["prLabels"]}
    assert load_module().summarize_github(data) == " ".join(words.get(part, part) for part in expected)


def test_gitlab_summaries():
    module = load_module()
    running = {"iid": 9, "state": "opened", "head_pipeline": {"status": "running"}, "detailed_merge_status": "not_approved"}
    assert module.summarize_gitlab(running) == f"!9 {HERDR['prGlyphs']['pending']} {HERDR['prLabels']['REVIEW_REQUIRED']}"
    assert module.summarize_gitlab({"iid": 2, "state": "merged"}) == f"!2 {HERDR['prLabels']['MERGED']}"

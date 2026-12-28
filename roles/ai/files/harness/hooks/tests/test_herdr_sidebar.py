"""The herdr sidebar reporter: which tokens reach herdr, and how rarely.

herdr-sidebar.sh runs on every Claude turn through the status line and on Claude's
PermissionRequest, Notification and Stop hooks, so the two failures that matter are a herdr
spawn on every turn and a token that silently stops being reported. A fake `herdr` on PATH
records every call, which is what each test asserts against.
"""

import importlib.machinery
import importlib.util
import itertools
import json
import os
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
program = os.path.basename(sys.argv[0])
if program == "gh":
    # The PRs this forge has, by URL; a branch is asked for by name and matched on its "head".
    asked = sys.argv[3]
    prs = json.loads(os.environ.get("FAKE_PRS", "{{}}"))
    if sys.argv[1] == "api":
        found = next(pr for pr in prs.values() if f"id={{pr['id']}}" in sys.argv)
        if found["threads"] is None:
            sys.exit("rate limited")
        print(json.dumps({{"data": {{"node": {{
            "reviewThreads": {{"nodes": [{{"isResolved": False}}] * found["threads"] + [{{"isResolved": True}}]}},
            "repository": {{"pullRequests": {{"nodes": [{{"number": n}} for n in found["parents"]]}}}},
        }}}}}}))
        sys.exit()
    found = prs.get(asked) or next((pr for pr in prs.values() if pr["head"] == asked), None)
    if found is None:
        sys.exit("no pull requests found")
    print(json.dumps(found))
if program == "herdr" and sys.argv[1:3] == ["tab", "get"]:
    print(json.dumps({{"result": {{"type": "tab_info", "tab": {{"label": os.environ["FAKE_TAB"]}}}}}}))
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
    assert module.ticket_text(str(worktree / "src"), "") == "cross-org T-039 R1"
    assert module.ticket_text(str(env["repo"]), "") == ""


API, WEB = "https://github.com/acme/acme-api", "https://github.com/acme/acme-web"


def pr(url, head, state="OPEN", review="", conclusion="SUCCESS", mergeable="MERGEABLE", merge="CLEAN", draft=False, threads=0, parents=()):
    checks = [{"name": "lint", "status": "COMPLETED", "conclusion": conclusion}] if conclusion else []
    return {
        "number": int(url.rsplit("/", 1)[1]), "url": url, "head": head, "state": state,
        "reviewDecision": review, "statusCheckRollup": checks, "mergeable": mergeable,
        "id": url, "title": f"Title of {head}", "isDraft": draft, "baseRefName": "main", "mergeStateStatus": merge,
        "threads": threads, "parents": list(parents),
    }


def forge(env, *prs):
    env["env"]["FAKE_PRS"] = json.dumps({found["url"]: found for found in prs})


def as_pane(env, pane, **extra):
    return {**env, "env": {**env["env"], "HERDR_PANE_ID": pane, **extra}}


def records(env):
    return {path: path.stat().st_mtime_ns for path in (env["tmp"] / "cache" / "herdr-sidebar").glob("record-*.json")}


def wait_for_record(env, before):
    deadline = time.monotonic() + 10
    while records(env) == before:
        assert time.monotonic() < deadline, "the poll wrote no record"
        time.sleep(0.05)


def poll(env, cwd):
    """A turn that starts a poll, waited for until its record lands."""
    before = records(env)
    statusline(env, cwd=cwd)
    wait_for_record(env, before)


def forget_polls(env):
    """The refresh window has passed: the next turn polls, and no reading is recent."""
    cache = env["tmp"] / "cache" / "herdr-sidebar"
    for path in cache.glob("prpoll-*.json"):
        path.unlink()
    for path in cache.glob("record-*.json"):
        data = json.loads(path.read_text())
        for found in data["prs"].values():
            found["at"] -= HERDR["prRefreshSeconds"]
        path.write_text(json.dumps(data))


def last_token(env, scope, target, name):
    """The value herdr holds for a token, "" once cleared or never set."""
    value = ""
    for call in calls(env):
        if call[:3] != [scope, "report-metadata", target]:
            continue
        for flag, arg in itertools.pairwise(call):
            if flag == "--token" and arg.startswith(f"{name}="):
                value = arg.split("=", 1)[1]
            elif flag == "--clear-token" and arg == name:
                value = ""
    return value


@pytest.fixture
def work(env):
    """A home repo `acme` whose `.work` links to a vault, with two repositories checked out in it."""
    vault, home = env["tmp"] / "vault" / "acme", env["tmp"] / "acme"
    vault.mkdir(parents=True)
    home.mkdir()
    (home / ".work").symlink_to(vault)
    env["env"].pop("WORK_ROOT", None)
    for name, url in (("acme-api", API), ("acme-web", WEB)):
        git(env["tmp"], "init", "-q", "-b", "main", str(home / name))
        git(home / name, "commit", "-q", "--allow-empty", "-m", "init")
        git(home / name, "remote", "add", "origin", f"{url}.git")
    env["home"], env["vault"] = home, vault
    return env


def ticket(work, number, title, *urls):
    folder = work["vault"] / "cross-org" / "tickets" / f"T-{number}-slug"
    folder.mkdir(parents=True, exist_ok=True)
    listed = "".join(f"\n  - repo: {url}" for url in urls)
    (folder / "ticket.md").write_text(
        f"---\nid: T-{number}\nbranch: feature/t{number}\npr:{listed}\nexternal-key:\n---\n\n# T-{number}: {title}\n"
    )


def checkout(work, repo, number):
    path = work["home"] / repo / ".worktrees" / f"cross-org-t-{number}"
    git(work["home"] / repo, "worktree", "add", "-q", "-b", f"feature/t{number}", str(path))
    return path


def shown(work, cwd):
    done = subprocess.run(
        [sys.executable, str(HOOK), "show", "--cwd", str(cwd)], env=work["env"], check=True, capture_output=True, text=True,
    )
    return json.loads(done.stdout)


PASS, FAIL = HERDR["prGlyphs"]["pass"], HERDR["prGlyphs"]["fail"]


def test_a_branch_without_a_ticket_shows_its_pr_and_polls_once_per_refresh(env):
    git(env["repo"], "remote", "add", "origin", f"{API}.git")
    forge(env, pr(f"{API}/pull/7", "main", review="APPROVED"))
    poll(env, env["repo"])
    out = statusline(env)
    expected = f"#7 {PASS} {HERDR['prLabels']['APPROVED']}"
    assert expected in out
    assert last_token(env, "pane", PANE, TOKENS["pr"]) == expected
    assert last_token(env, "workspace", WORKSPACE, TOKENS["pr"]) == expected
    time.sleep(0.5)
    assert len([call for call in calls(env, "gh") if call[0] == "pr"]) == 1, "a turn inside the refresh window must not poll again"


def test_every_refresh_timer_uses_the_shared_interval():
    seconds = HERDR["sessionRefreshSeconds"]
    settings = json.loads((HARNESS / "adapters" / "claude" / "settings.json").read_text())
    mod = (HARNESS / "adapters" / "claude" / "mods" / "cc-pr" / "hooks" / "register.js").read_text()
    assert settings["statusLine"]["refreshInterval"] == seconds
    assert f"REFRESH_MS = {seconds} * 1000" in mod


def test_the_workspace_pr_expires_unless_it_is_sent_again(env):
    git(env["repo"], "remote", "add", "origin", f"{API}.git")
    forge(env, pr(f"{API}/pull/7", "main"))
    poll(env, env["repo"])
    statusline(env)
    statusline(env)
    sent = [call for call in calls(env) if "--ttl-ms" in call]
    assert [call[-1] for call in sent] == [str(HERDR["prTtlSeconds"] * 1000)]
    state = env["tmp"] / "cache" / "herdr-sidebar" / f"workspace-pr-{WORKSPACE}.json"
    data = json.loads(state.read_text())
    state.write_text(json.dumps({**data, "at": data["at"] - HERDR["prTtlSeconds"] / 2 - 1}))
    statusline(env)
    assert len([call for call in calls(env) if "--ttl-ms" in call]) == 2


def test_each_tab_shows_every_pr_of_its_own_ticket(work):
    """Two tickets in one workspace, one of them across two repositories."""
    forge(work, pr(f"{API}/pull/31", "feature/t013"), pr(f"{WEB}/pull/28", "feature/t013"), pr(f"{API}/pull/37", "feature/t129", conclusion="FAILURE"))
    ticket(work, "013", "Draft order", f"{API}/pull/31", f"{WEB}/pull/28")
    ticket(work, "129", "Test seed", f"{API}/pull/37")
    first, second = as_pane(work, "w1:p1"), as_pane(work, "w1:p2")
    draft, seed = checkout(work, "acme-api", "013"), checkout(work, "acme-api", "129")
    poll(first, draft)
    poll(second, seed)
    out = statusline(first, cwd=draft)
    statusline(second, cwd=seed)
    both = f"api#31 {PASS}{HERDR['prSeparator']}web#28 {PASS}"
    assert "cross-org T-013 Draft order" in out, "the title is found through .work, without WORK_ROOT"
    assert both in out
    assert last_token(work, "pane", "w1:p1", TOKENS["pr"]) == both
    assert last_token(work, "pane", "w1:p1", TOKENS["ticket"]) == "T-013"
    assert last_token(work, "pane", "w1:p2", TOKENS["pr"]) == f"api#37 {FAIL}"
    assert last_token(work, "workspace", WORKSPACE, TOKENS["pr"]) == f"3 {HERDR['prPlural']} {FAIL}"
    assert last_token(work, "workspace", WORKSPACE, TOKENS["ticket"]) == "", "two tickets have no single name"


def test_a_pr_another_harness_opened_reaches_an_idle_session_on_the_ticket(work):
    """Claude sits on the ticket's web half while pi delivers its api half."""
    ticket(work, "013", "Draft order")
    api, web = checkout(work, "acme-api", "013"), checkout(work, "acme-web", "013")
    forge(work)
    poll(work, web)
    assert "#31" not in statusline(work, cwd=web)
    forge(work, pr(f"{API}/pull/31", "feature/t013"))
    before = records(work)
    pi = as_pane(work, "w1:p9")
    subprocess.run([sys.executable, str(HOOK), "report", "--cwd", str(api)], env=pi["env"], check=True, capture_output=True)
    wait_for_record(work, before)
    assert f"api#31 {PASS}" in statusline(work, cwd=web)


def test_a_session_in_the_home_repo_is_linked_by_its_tab_name(work):
    ticket(work, "129", "Test seed", f"{API}/pull/37")
    forge(work, pr(f"{API}/pull/37", "feature/t129"))
    tab = as_pane(work, "w1:p3", HERDR_TAB_ID="w1:t3", FAKE_TAB="T-129")
    poll(tab, work["home"])
    out = statusline(tab, cwd=work["home"])
    assert "cross-org T-129 Test seed" in out and f"api#37 {PASS}" in out
    other = as_pane(work, "w1:p4", HERDR_TAB_ID="w1:t4", FAKE_TAB="cross-org work")
    assert "T-129" not in statusline(other, cwd=work["home"])


def test_a_tab_name_two_works_share_links_neither(work):
    ticket(work, "129", "Test seed")
    (work["vault"] / "other" / "tickets" / "T-129-else").mkdir(parents=True)
    tab = as_pane(work, "w1:p3", HERDR_TAB_ID="w1:t3", FAKE_TAB="T-129")
    assert "T-129" not in statusline(tab, cwd=work["home"])


def test_the_action_names_only_prs_that_wait_on_their_author(work):
    ticket(work, "013", "Draft order", f"{API}/pull/31", f"{WEB}/pull/28")
    api = checkout(work, "acme-api", "013")
    needs = HERDR["prNeeds"]
    forge(work, pr(f"{API}/pull/31", "feature/t013", conclusion="FAILURE", mergeable="CONFLICTING"), pr(f"{WEB}/pull/28", "x"))
    poll(work, api)
    assert shown(work, api)["action"] == f"api#31 {needs['fail']}, {needs['conflict']}"
    forge(work, pr(f"{API}/pull/31", "feature/t013", state="MERGED", conclusion="FAILURE"), pr(f"{WEB}/pull/28", "x"))
    forget_polls(work)
    poll(work, api)
    assert shown(work, api)["action"] == "", "a merged PR waits on nobody"


def test_the_rows_put_the_pr_that_waits_on_you_first(work):
    ticket(work, "013", "Draft order", f"{API}/pull/31", f"{WEB}/pull/28")
    review = work["vault"] / "cross-org" / "tickets" / "T-013-slug" / "reviews"
    for number, status in ((2, "open"), (10, "fixed")):
        (review / f"R{number}").mkdir(parents=True)
        (review / f"R{number}" / "round.md").write_text(f"---\nstatus: {status}\npr: {WEB}/pull/28\n---\n")
    forge(work, pr(f"{API}/pull/31", "feature/t013", review="REVIEW_REQUIRED"), pr(f"{WEB}/pull/28", "x", conclusion="FAILURE", threads=2))
    api = checkout(work, "acme-api", "013")
    poll(work, api)
    web, waiting = shown(work, api)["prs"]
    assert (web["name"], web["owner"], web["step"]) == ("acme-web#28", "you", HERDR["prSteps"]["fail"])
    assert (web["failing"], web["threads"], web["round"]) == (["lint"], 2, "R10 fixed"), "the latest round is by number"
    assert (waiting["name"], waiting["owner"], waiting["round"]) == ("acme-api#31", "others", None)
    assert not web["stale"]


READY = {
    "state": "OPEN", "checks": "pass", "needs": [], "review": "APPROVED", "threads": 0, "merge": "CLEAN", "draft": False, "parent": None,
}


@pytest.mark.parametrize(("change", "review_round", "owner", "step"), [
    ({}, None, "ready", "ready"),
    ({}, {"number": 2, "status": "fixed"}, "ready", "ready"),
    ({}, {"number": 2, "status": "triaged"}, "you", "round"),
    ({"threads": 3}, None, "you", "threads"),
    ({"threads": None}, None, "others", "unknown"),
    ({"merge": "UNKNOWN"}, None, "others", "unknown"),
    ({"draft": True}, None, "you", "draft"),
    ({"parent": "#4"}, None, "others", "parent"),
    ({"merge": "BEHIND"}, None, "you", "behind"),
    ({"merge": "BLOCKED"}, None, "others", "blocked"),
    ({"checks": "pending", "draft": True}, None, "others", "pending"),
    ({"checks": "fail", "needs": ["fail", "conflict"]}, None, "you", "conflict"),
])
def test_the_next_step_is_the_most_blocking_reason(change, review_round, owner, step):
    found = {**READY, **change}
    number = review_round["number"] if step == "round" else found["threads"]
    expected = HERDR["prSteps"][step].format(n=number, parent=found["parent"])
    assert load_module()._next_step(found, review_round) == (owner, expected)


def test_a_record_from_before_the_new_fields_still_makes_a_row():
    old = {"url": f"{API}/pull/7", "repo": "acme-api", "number": 7, "ref": "#7", "state": "OPEN", "checks": None, "text": "#7", "needs": [], "at": 1}
    row = load_module()._pr_row(old, None)
    assert (row["owner"], row["threads"], row["stale"]) == ("others", None, True)


def test_an_unanswered_thread_count_is_not_zero(env):
    git(env["repo"], "remote", "add", "origin", f"{API}.git")
    forge(env, pr(f"{API}/pull/7", "main", threads=None))
    poll(env, env["repo"])
    row, = shown(env, env["repo"])["prs"]
    assert row["threads"] is None and row["owner"] != "ready"


def test_gitlab_details(monkeypatch):
    module = load_module()
    asked = []
    note = {"resolvable": True, "resolved": False}
    answers = {
        "discussions": [{"notes": [note, note]}, {"notes": [{**note, "resolved": True}]}, {"notes": [{"resolvable": False}]}],
        "source_branch=feature%2Fbase": [{"iid": 4}],
        "jobs": [{"name": "e2e"}, {"name": "flaky", "allow_failure": True}],
    }

    def answer(argv, cwd):
        asked.append(argv)
        return next(found for part, found in answers.items() if part in argv[-1])

    monkeypatch.setattr(module, "_ask_json", answer)
    data = {
        "web_url": "https://gitlab.acme.com/group/sub/api/-/merge_requests/9", "target_branch": "feature/base",
        "head_pipeline": {"id": 5, "status": "failed"},
    }
    assert module.gitlab_details(None, data) == {"threads": 1, "parent": "!4", "failing": ["e2e"]}
    assert all(argv[3] == "gitlab.acme.com" and argv[4].startswith("projects/group%2Fsub%2Fapi/") for argv in asked)


def test_a_forge_that_does_not_answer_keeps_the_last_reading(work, monkeypatch):
    for name, value in work["env"].items():
        monkeypatch.setenv(name, value)
    module = load_module()
    ticket(work, "013", "Draft order", f"{API}/pull/31")
    api = checkout(work, "acme-api", "013")
    folder = str(work["vault"] / "cross-org" / "tickets" / "T-013-slug")
    monkeypatch.setenv("FAKE_PRS", json.dumps({f"{API}/pull/31": pr(f"{API}/pull/31", "feature/t013")}))
    module.poll_prs(str(api), "r", "feature/t013", folder)
    forget_polls(work)
    monkeypatch.setenv("FAKE_PRS", "not json")
    module.poll_prs(str(api), "r", "feature/t013", folder)
    assert [found["ref"] for found in module._live_prs("r")] == ["#31"]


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


@pytest.mark.parametrize(("state", "review", "checks", "expected"), [
    ("OPEN", "CHANGES_REQUESTED", [{"status": "COMPLETED", "conclusion": "SUCCESS"}, {"state": "FAILURE"}],
     ["#3", "fail", "CHANGES_REQUESTED"]),
    ("OPEN", "REVIEW_REQUIRED", [{"status": "IN_PROGRESS", "conclusion": ""}], ["#3", "pending", "REVIEW_REQUIRED"]),
    ("MERGED", None, [], ["#3", "MERGED"]),
    ("OPEN", "", [], ["#3"]),
])
def test_github_summaries(state, review, checks, expected):
    words = {**HERDR["prGlyphs"], **HERDR["prLabels"]}
    data = {**pr(f"{API}/pull/3", "main", state=state, review=review), "statusCheckRollup": checks}
    assert load_module().pr_from_github(data)["text"] == " ".join(words.get(part, part) for part in expected)


def test_gitlab_summaries():
    module = load_module()
    url = "https://gitlab.com/group/sub/acme-api/-/merge_requests"
    running = {"iid": 9, "web_url": f"{url}/9", "state": "opened", "head_pipeline": {"status": "running"}, "detailed_merge_status": "not_approved"}
    found = module.pr_from_gitlab(running)
    assert found["text"] == f"!9 {HERDR['prGlyphs']['pending']} {HERDR['prLabels']['REVIEW_REQUIRED']}"
    assert (found["repo"], found["number"]) == ("acme-api", 9)
    merged = module.pr_from_gitlab({"iid": 2, "web_url": f"{url}/2", "state": "merged"})
    assert merged["text"] == f"!2 {HERDR['prLabels']['MERGED']}"

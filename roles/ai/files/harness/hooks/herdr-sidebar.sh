#!/usr/bin/env python3
# vim: ft=python
# Kept as .sh like every hook beside it; the shebang selects Python.
"""herdr sidebar reporter: what herdr cannot see for itself, handed to it as metadata tokens.

herdr renders its agent and space rows from tokens a pane or a workspace reports, and only
the agent knows its context fill, its ticket or why it is waiting. This is the one reporter
behind those tokens, reached five ways:

    statusline.sh imports it      each Claude turn and on a timer: branch, context, ticket, PRs, usage
    herdr-sidebar.sh report       pi's footer, on a change and on a timer; prints the session's view
    herdr-sidebar.sh show         the same view and nothing reported, plus a row per PR, for the cc-pr mod
    herdr-sidebar.sh [hook]       Claude's prompt, session lifecycle and blocked-state hooks
    herdr-sidebar.sh pr / usage   the detached PR poll, and herdr's tab bar command

PRs belong to a ticket rather than to a session: each poll writes one record per ticket (or per
repository and branch, without one), and every session on that ticket reads it, whichever
harness opened the PR.

Every path is best effort and silent. A status line and a hook both run on the agent's hot
path, and a sidebar is never worth an error there, so a failure leaves the token as it was.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import quote


def _vocabulary():
    """statusline.json, one directory up, found through realpath as every reader does."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "statusline.json")
    try:
        with open(path, encoding="utf-8") as fh:
            loaded = json.load(fh)
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


VOCAB = _vocabulary()


def _section(parent, key):
    found = parent.get(key)
    return found if isinstance(found, dict) else {}


HERDR = _section(VOCAB, "herdr")
TOKENS = _section(HERDR, "tokens")
PR_GLYPHS = _section(HERDR, "prGlyphs")
PR_LABELS = _section(HERDR, "prLabels")
PR_NEEDS = _section(HERDR, "prNeeds")
PR_REVIEWS = _section(HERDR, "prReviews")
PR_MERGE = _section(HERDR, "prMerge")
PR_STEPS = _section(HERDR, "prSteps")
WAITING = _section(HERDR, "waiting")
LABELS = _section(VOCAB, "labels")

# Branch names follow `<type>/<TICKET>-<slug>`, where the ticket is a Jira key or `gh-<n>`.
TICKET = re.compile(r"^[a-z]+/((?:[A-Z][A-Z0-9]*|gh)-\d+)-")
# The work bundle builds a ticket in `<checkout>/.worktrees/<work-id>-t-<nnn>`, and a review round's
# fix in the same name plus `-r<n>`. Its ticket id is private, so it never reaches the branch.
WORK_WORKTREE = re.compile(r"^(.+)-t-(\d+)(?:-r(\d+))?$")
WORK_TAB = re.compile(r"\bT-\d+\b")
PR_URL = re.compile(r"https?://[^\s\"'<>]+?/(?:pull|merge_requests)/\d+")
PR_REPO = re.compile(r"/([^/]+)/(?:-/)?(?:pull|merge_requests)/(\d+)$")
WORK_TITLE = re.compile(r"^# (?:T-\d+:\s*)?(.+)$", re.MULTILINE)
# Claude's Notification types that mean the agent waits on an answer rather than a permission;
# a permission prompt also arrives as PermissionRequest, which names the tool.
INPUT_NOTIFICATIONS = frozenset({"elicitation_dialog", "elicitation_url_dialog", "agent_needs_input"})
FAILED_CHECKS = frozenset({"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"})
PENDING_CHECKS = frozenset({"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"})
PENDING_PIPELINES = frozenset({"created", "pending", "running", "preparing", "scheduled", "waiting_for_resource"})
FAILED_PIPELINES = frozenset({"failed", "canceled"})
MERGEABLE = frozenset({"CLEAN", "UNSTABLE", "HAS_HOOKS"})
GITLAB_MERGE = {
    "mergeable": "CLEAN", "need_rebase": "BEHIND", "conflict": "DIRTY",
    "checking": "UNKNOWN", "unchecked": "UNKNOWN", "preparing": "UNKNOWN", "approvals_syncing": "UNKNOWN",
}
# What `gh pr view` cannot answer: the review threads, and the open PR this one is stacked on.
GITHUB_DETAILS = """query($id: ID!, $base: String!) { node(id: $id) { ... on PullRequest {
  reviewThreads(first: 100) { nodes { isResolved } }
  repository { pullRequests(headRefName: $base, states: OPEN, first: 1) { nodes { number } } } } } }"""
ROUND_DIR = re.compile(r"^R(\d+)$")
ROUND_STATUS = re.compile(r"^status:\s*(\S+)", re.MULTILINE)
# The order the PR pane lists its rows in, by who has to move next.
STEP_OWNERS = ("you", "ready", "others", "done")
GITLAB_REVIEW = {"not_approved": "REVIEW_REQUIRED", "requested_changes": "CHANGES_REQUESTED"}


def _text(mapping, key):
    found = mapping.get(key)
    return found if isinstance(found, str) and found else None


def _number(key):
    found = HERDR.get(key)
    return found if isinstance(found, int) and found > 0 else None


def token(name):
    return _text(TOKENS, name)


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "herdr-sidebar")


def _state_path(kind, ident):
    return os.path.join(cache_dir(), f"{kind}-{re.sub(r'[^A-Za-z0-9_.-]', '_', ident)}.json")


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            loaded = json.load(fh)
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _save(path, data):
    """Written through a rename, because a detached PR poll and a status line can race."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        scratch = f"{path}.{os.getpid()}"
        with open(scratch, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(scratch, path)
    except OSError:
        pass


def _inside():
    """The running herdr server, or None outside one.

    The socket's inode stands for the server: a restart drops every reported token and
    recreates the socket, so a cache keyed on it re-reports instead of trusting a dead server.
    """
    if os.environ.get("HERDR_ENV") != "1":
        return None
    sock = os.environ.get("HERDR_SOCKET_PATH")
    herdr = os.environ.get("HERDR_BIN_PATH") or shutil.which("herdr")
    source = _text(HERDR, "source")
    if not sock or not herdr or not source:
        return None
    try:
        server = os.stat(sock).st_ino
    except OSError:
        return None
    return {
        "herdr": herdr,
        "server": server,
        "source": source,
        "pane": os.environ.get("HERDR_PANE_ID"),
        "workspace": os.environ.get("HERDR_WORKSPACE_ID"),
        "tab": os.environ.get("HERDR_TAB_ID"),
    }


def _run(argv, cwd=None, timeout=2):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    return done


def _herdr(ctx, args):
    done = _run([ctx["herdr"], *args])
    return done is not None and done.returncode == 0


def _metadata_args(ctx, scope, target):
    return [scope, "report-metadata", target, "--source", ctx["source"]]


def patch_tokens(ctx, scope, target, wanted, *, cache_kind=None, ttl=None):
    """Send only the tokens whose value moved since this server last accepted them.

    With a ttl herdr drops them once nothing reports any more, so an unmoved value is sent again
    halfway through it.
    """
    if not target or not wanted:
        return
    path = _state_path(cache_kind or scope, target)
    state = _load(path)
    known = state.get("tokens") if state.get("server") == ctx["server"] else None
    known = known if isinstance(known, dict) else {}
    now = time.time()
    expiring = bool(ttl) and now - float(state.get("at") or 0) > ttl / 2
    changed = {name: value for name, value in wanted.items() if known.get(name, "") != value or (value and expiring)}
    if not changed:
        return
    args = _metadata_args(ctx, scope, target)
    for name, value in changed.items():
        args += ["--token", f"{name}={value}"] if value else ["--clear-token", name]
    if ttl and any(changed.values()):
        args += ["--ttl-ms", str(ttl * 1000)]
    if _herdr(ctx, args):
        _save(path, {**state, "server": ctx["server"], "at": now, "tokens": {**known, **changed}})


def _git(cwd, *args):
    done = _run(["git", "-C", cwd, *args], timeout=1)
    return done.stdout.strip() if done is not None and done.returncode == 0 else None


def repo_facts(cwd):
    """(branch, linked) for cwd, or None outside a repository or on an unborn branch.

    `linked` marks a linked worktree. `wt` and herdr both label a worktree's workspace with
    its branch, so there the agent row leaves the branch out rather than print it twice.
    """
    if not cwd or not os.path.isdir(cwd):
        return None
    out = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD", "--git-dir", "--git-common-dir")
    lines = out.splitlines() if out else []
    if len(lines) != 3:
        return None
    branch, git_dir, common_dir = lines
    linked = os.path.realpath(os.path.join(cwd, git_dir)) != os.path.realpath(os.path.join(cwd, common_dir))
    return ("" if branch == "HEAD" else branch), linked


def _work_root(cwd):
    """WORK_ROOT, else the nearest `.work` above cwd and below home, as the work bundle resolves it."""
    root = os.environ.get("WORK_ROOT")
    if root:
        return root
    home = os.path.expanduser("~")
    directory = os.path.abspath(cwd) if cwd else home
    while directory not in (home, os.path.dirname(directory)):
        if os.path.isdir(os.path.join(directory, ".work")):
            return os.path.join(directory, ".work")
        directory = os.path.dirname(directory)
    return None


def _ticket_dirs(root, work, ticket):
    if not root:
        return []
    return glob.glob(os.path.join(glob.escape(root), work, "tickets", f"{ticket}-*", ""))


def worktree_ticket(cwd):
    """The work bundle ticket a `.worktrees/<work-id>-t-<nnn>` directory builds, or None."""
    parts = os.path.normpath(cwd or "").split(os.sep)
    if ".worktrees" not in parts[:-1]:
        return None
    found = WORK_WORKTREE.match(parts[parts.index(".worktrees") + 1])
    if not found:
        return None
    work, ticket = found.group(1), f"T-{found.group(2)}"
    dirs = _ticket_dirs(_work_root(cwd), glob.escape(work), ticket)
    return {"work": work, "id": ticket, "round": found.group(3), "dir": dirs[0] if dirs else None, "built_here": True}


def tab_ticket(ctx, cwd):
    """The ticket the herdr tab is named after, for a session building it from the home repo.

    Only when exactly one open work has that ticket, because the name does not say which work.
    """
    root = _work_root(cwd)
    if not ctx or not ctx["tab"] or not root:
        return None
    found = WORK_TAB.search(_tab_label(ctx))
    dirs = _ticket_dirs(root, "*", found.group(0)) if found else []
    if len(dirs) != 1:
        return None
    work = os.path.basename(os.path.dirname(os.path.dirname(os.path.normpath(dirs[0]))))
    return {"work": work, "id": found.group(0), "round": None, "dir": dirs[0], "built_here": False}


def _tab_label(ctx):
    """The tab's name, asked of herdr once per refresh rather than once per turn."""
    path = _state_path("tab", ctx["tab"])
    state = _load(path)
    if time.time() - float(state.get("at") or 0) < (_number("prRefreshSeconds") or 0):
        return _text(state, "label") or ""
    done = _run([ctx["herdr"], "tab", "get", ctx["tab"]])
    try:
        data = json.loads(done.stdout) if done is not None and done.returncode == 0 else {}
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    label = _text(_section(_section(data, "result") or data, "tab"), "label") or ""
    _save(path, {"label": label, "at": time.time()})
    return label


def ticket_text(cwd, branch, work=None):
    """`KEY title` for a ticket branch, the title being the description s-task records."""
    found = TICKET.match(branch or "")
    if not found:
        return work_ticket_text(work or worktree_ticket(cwd))
    title = _git(cwd, "config", f"branch.{branch}.description")
    first = title.splitlines()[0].strip() if title else ""
    return f"{found.group(1)} {first}" if first else found.group(1)


def _work_ticket_id(work):
    return f"{work['id']} R{work['round']}" if work["round"] else work["id"]


def work_ticket_text(work):
    """`<work-id> T-<nnn> [R<n>] title` for a work bundle ticket, "" without one."""
    if not work:
        return ""
    label = f"{work['work']} {_work_ticket_id(work)}"
    body = _ticket_parts(work)[1]
    heading = WORK_TITLE.search(body)
    return f"{label} {heading.group(1).strip()}" if heading else label


def _ticket_parts(work):
    """(frontmatter, body) of the ticket's ticket.md, both "" when it cannot be read."""
    return _frontmatter(os.path.join(work["dir"], "ticket.md")) if work and work["dir"] else ("", "")


def _frontmatter(path):
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return "", ""
    if not text.startswith("---"):
        return "", text
    _, front, body = (text.split("---", 2) + ["", ""])[:3]
    return front, body


def _listed_prs(work):
    return _pr_field(_ticket_parts(work)[0])


def _pr_field(front):
    """The PR URLs in the `pr` field of a frontmatter, inline or one per repository below it."""
    urls, inside = [], False
    for line in front.splitlines():
        if line[:1] not in ("", " ", "\t", "-"):
            inside = line.startswith("pr:")
        if inside:
            urls += PR_URL.findall(line)
    return urls


def context_tokens(pct):
    tokens = {}
    step = _number("contextStepPct") or 1
    handoff = VOCAB.get("handoffPct")
    known = isinstance(pct, (int, float))
    if token("context"):
        tokens[token("context")] = f"{int(pct) // step * step}%" if known else ""
    if token("handoff"):
        due = known and isinstance(handoff, int) and pct >= handoff
        tokens[token("handoff")] = (_text(LABELS, "handoff") or "") if due else ""
    return tokens


def branch_text(branch):
    """The branch behind the git-branch glyph Starship uses, so it never reads as a workspace."""
    if not branch:
        return ""
    mark = _text(HERDR, "branchGlyph")
    return f"{mark} {branch}" if mark else branch


def report_agent(cwd, context_pct=None, last_prompt=None):
    """Everything an agent turn knows, reported to herdr, and the session's view for its own footer."""
    ctx = _inside()
    if ctx and last_prompt is not None:
        report_last_prompt(last_prompt, ctx)
    facts = repo_facts(cwd)
    branch = facts[0] if facts else ""
    found = _session(ctx, cwd, branch)
    if not ctx:
        return found["view"]

    pane = context_tokens(context_pct)
    if token("branch"):
        pane[token("branch")] = "" if not facts or facts[1] else branch_text(branch)
    if token("pr"):
        pane[token("pr")] = found["view"]["pr"]
        if token("ticket"):
            pane[token("ticket")] = found["short"] if found["view"]["pr"] else ""
    patch_tokens(ctx, "pane", ctx["pane"], pane)
    _report_workspace(ctx, found)
    _maybe_poll_prs(ctx, cwd, branch, found)
    return found["view"]


def session_view(cwd):
    """The view for a session in cwd and a row per PR, read from the records and never polled."""
    facts = repo_facts(cwd)
    found = _session(_inside(), cwd, facts[0] if facts else "")
    rounds = _review_rounds(found["work"])
    rows = [_pr_row(pr, rounds.get(pr["url"])) for pr in _live_prs(found["record"])]
    return {**found["view"], "prs": sorted(rows, key=lambda row: STEP_OWNERS.index(row["owner"]))}


def _review_rounds(work):
    """The latest local review round of each PR of a work ticket, by PR URL."""
    if not work or not work["dir"]:
        return {}
    rounds = {}
    for path in glob.glob(os.path.join(glob.escape(work["dir"]), "reviews", "R*", "round.md")):
        name = ROUND_DIR.match(os.path.basename(os.path.dirname(path)))
        front = _frontmatter(path)[0]
        status = ROUND_STATUS.search(front)
        if not name or not status:
            continue
        number = int(name.group(1))
        for url in _pr_field(front):
            if number > rounds.get(url, {"number": 0})["number"]:
                rounds[url] = {"number": number, "status": status.group(1)}
    return rounds


def _pr_row(pr, review_round):
    """One PR as the pane draws it. A record written before a field existed leaves it None."""
    owner, step = _next_step(pr, review_round)
    age = time.time() - float(pr.get("at") or 0)
    return {
        "name": f"{pr['repo']}{pr['ref']}", "url": pr["url"], "title": pr.get("title") or "",
        "open": pr["state"] == "OPEN", "owner": owner, "step": step,
        "checks": pr["checks"], "glyph": _text(PR_GLYPHS, pr["checks"]) if pr["checks"] else None,
        "failing": pr.get("failing") or [],
        "review": _text(PR_REVIEWS, pr.get("review") or "NONE"),
        "round": f"R{review_round['number']} {review_round['status']}" if review_round else None,
        "threads": pr.get("threads"), "merge": _text(PR_MERGE, pr.get("merge") or "UNKNOWN"),
        "draft": bool(pr.get("draft")), "parent": pr.get("parent"),
        "at": pr.get("at"), "stale": age > 3 * (_number("prRefreshSeconds") or 0),
    }


def _next_step(pr, review_round):
    """(who moves next, what they do), the most blocking reason first."""
    threads, merge, parent = pr.get("threads"), pr.get("merge"), pr.get("parent")
    if pr["state"] != "OPEN":
        return "done", _text(PR_LABELS, pr["state"]) or ""
    unfinished = review_round and review_round["status"] != "fixed"
    steps = (
        ("conflict" in pr["needs"], "you", "conflict"),
        (pr["checks"] == "fail", "you", "fail"),
        ("CHANGES_REQUESTED" in pr["needs"], "you", "changes"),
        (unfinished, "you", "round"),
        (threads, "you", "threads"),
        (pr["checks"] == "pending", "others", "pending"),
        (pr.get("draft"), "you", "draft"),
        (pr.get("review") == "REVIEW_REQUIRED", "others", "review"),
        (parent, "others", "parent"),
        (merge == "BEHIND", "you", "behind"),
        # Never "ready" on a reading that is missing: an unread thread count is not zero.
        (merge in MERGEABLE and threads == 0, "ready", "ready"),
        (merge in MERGEABLE or merge in (None, "UNKNOWN"), "others", "unknown"),
        (True, "others", "blocked"),
    )
    owner, key = next((owner, key) for applies, owner, key in steps if applies)
    number = review_round["number"] if key == "round" else threads
    return owner, (_text(PR_STEPS, key) or key).format(n=number, parent=parent)


def _session(ctx, cwd, branch):
    """What a session works on: its ticket, the record its PRs live in, and the texts shown for them."""
    keyed = TICKET.match(branch or "")
    work = None if keyed else worktree_ticket(cwd) or tab_ticket(ctx, cwd)
    if work:
        source = os.path.realpath(work["dir"]) if work["dir"] else f"{work['work']} {work['id']}"
        record = hashlib.sha256(source.encode()).hexdigest()[:16]
    else:
        record = _pr_key(cwd, branch)
    entries = _live_prs(record)
    home = _home_name(work)
    return {
        "work": work,
        "record": record,
        "short": _work_ticket_id(work) if work else keyed.group(1) if keyed else "",
        "view": {
            "ticket": ticket_text(cwd, branch, work),
            "pr": _prs_text(entries, home),
            "action": _action_text(entries, home),
        },
    }


def _home_name(work):
    """The home repo's name, which its repositories usually repeat as a prefix; None without a ticket."""
    if not work:
        return None
    if not work["dir"]:
        return ""
    root = os.path.normpath(os.path.join(work["dir"], "..", "..", ".."))
    return os.path.basename(os.path.dirname(root) if os.path.basename(root) == ".work" else root)


def _live_prs(record):
    """The PRs of a record that were read within the TTL, in a stable order."""
    ttl = _number("prTtlSeconds")
    if not record or not ttl:
        return []
    now = time.time()
    prs = _section(_load(_state_path("record", record)), "prs")
    live = [pr for pr in prs.values() if isinstance(pr, dict) and now - float(pr.get("at") or 0) <= ttl]
    return sorted(live, key=lambda pr: (pr["repo"], pr["number"]))


def _repo_label(pr, home):
    """A ticket spans repositories, so its PRs name theirs; a branch's PR is in the one at hand."""
    if home is None:
        return ""
    return pr["repo"].removeprefix(f"{home}-") if home else pr["repo"]


def _prs_text(entries, home):
    return _joined(f"{_repo_label(pr, home)}{pr['text']}" for pr in entries)


def _action_text(entries, home):
    """The PRs that wait on their author, and why; "" when none does."""
    waiting = [(pr, [PR_NEEDS[need] for need in pr["needs"] if _text(PR_NEEDS, need)]) for pr in entries]
    return _joined(f"{_repo_label(pr, home)}{pr['ref']} {', '.join(needs)}" for pr, needs in waiting if needs)


def _joined(parts):
    return (_text(HERDR, "prSeparator") or " ").join(parts)


def _report_workspace(ctx, found):
    """The space row: a lone ticket and its PRs in full, or only a count once there are several.

    herdr keeps one value per token and workspace, so which PR is whose is left to the agent rows.
    """
    ttl = _number("prTtlSeconds")
    if not ctx["workspace"] or not ctx["pane"] or not ttl:
        return
    path = _state_path("members", ctx["workspace"])
    now = time.time()
    members = {
        pane: member for pane, member in _load(path).items()
        if isinstance(member, dict) and now - float(member.get("at") or 0) <= ttl
    }
    view = found["view"]
    members.pop(ctx["pane"], None)
    if view["ticket"] or view["pr"]:
        members[ctx["pane"]] = {"record": found["record"], "ticket": view["ticket"], "pr": view["pr"], "at": now}
    _save(path, members)
    if token("ticket"):
        tickets = {member["ticket"] for member in members.values() if member["ticket"]}
        patch_tokens(ctx, "workspace", ctx["workspace"], {token("ticket"): tickets.pop() if len(tickets) == 1 else ""})
    if token("pr"):
        shown = {member["record"]: member["pr"] for member in members.values() if member["pr"]}
        text = next(iter(shown.values())) if len(shown) == 1 else _count_text(shown)
        patch_tokens(ctx, "workspace", ctx["workspace"], {token("pr"): text}, cache_kind="workspace-pr", ttl=ttl)


def _count_text(records):
    """`3 PRs ✗ changes`: how many are open and the worst state among them."""
    prs = [pr for record in records for pr in _live_prs(record)]
    if not prs:
        return ""
    noun = _text(HERDR, "prPlural") or ""
    unmerged = [pr for pr in prs if pr["state"] == "OPEN"]
    if not unmerged:
        return " ".join(part for part in (str(len(prs)), noun, _text(PR_LABELS, "MERGED")) if part)
    checks = {pr["checks"] for pr in unmerged}
    worst = next((state for state in ("fail", "pending", "pass") if state in checks), None)
    changes = any("CHANGES_REQUESTED" in pr["needs"] for pr in unmerged)
    parts = [str(len(unmerged)), noun, _text(PR_GLYPHS, worst) if worst else None, _text(PR_LABELS, "CHANGES_REQUESTED") if changes else None]
    return " ".join(part for part in parts if part)


def _maybe_poll_prs(ctx, cwd, branch, found):
    """Start a detached PR poll when this session's last one is older than the refresh.

    Detached because the status line must never wait on the network. The timestamp is written
    before the spawn so the next turn does not start a second poll while this one runs. Sessions
    on one ticket each poll, because each may be the only one on its repository's branch.
    """
    refresh = _number("prRefreshSeconds")
    record, work = found["record"], found["work"]
    if not token("pr") or not refresh or not record:
        return
    path = _state_path("prpoll", f"{record}-{_pr_key(cwd, branch) or 'tab'}")
    if time.time() - float(_load(path).get("at") or 0) < refresh:
        return
    _save(path, {"at": time.time()})
    argv = [sys.executable, os.path.realpath(__file__), "pr", "--cwd", cwd, "--record", record]
    # A session linked by its tab name sits on some other branch, whose PR is not the ticket's.
    if branch and (not work or work["built_here"]):
        argv += ["--branch", branch]
    if work:
        argv += ["--ticket-dir", work["dir"] or ""]
    try:
        subprocess.Popen(
            argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError:
        pass


def _pr_key(cwd, branch):
    """One cache slot per repository and branch.

    A herdr workspace holds panes on many branches, and a cross-repo change gives several repos
    the same branch name, so neither the workspace nor the branch alone names one PR.
    """
    if not branch:
        return None
    common_dir = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common_dir:
        return None
    return hashlib.sha256(f"{os.path.realpath(common_dir)}\n{branch}".encode()).hexdigest()[:16]


def _checks_from_github(rollup):
    if not isinstance(rollup, list) or not rollup:
        return None
    verdict = "pass"
    for check in rollup:
        if not isinstance(check, dict):
            continue
        outcome = check.get("conclusion") or check.get("state") or ""
        status = check.get("status")
        if outcome in FAILED_CHECKS:
            return "fail"
        if (status and status != "COMPLETED") or outcome in PENDING_CHECKS:
            verdict = "pending"
    return verdict


def _failed_names(rollup):
    checks = [check for check in rollup or [] if isinstance(check, dict)]
    failed = [check for check in checks if (check.get("conclusion") or check.get("state")) in FAILED_CHECKS]
    return list(dict.fromkeys(name for check in failed if (name := check.get("name") or check.get("context"))))


def _checks_from_gitlab(pipeline):
    status = pipeline.get("status") if isinstance(pipeline, dict) else None
    if status == "success":
        return "pass"
    if status in FAILED_PIPELINES:
        return "fail"
    if status in PENDING_PIPELINES:
        return "pending"
    return None


def _summary(number, state, checks, review):
    closed = _text(PR_LABELS, state) if state in ("MERGED", "CLOSED") else None
    if closed:
        return f"{number} {closed}"
    parts = [number, _text(PR_GLYPHS, checks) if checks else None, _text(PR_LABELS, review) if review else None]
    return " ".join(part for part in parts if part)


def _needs(checks, review, conflicts):
    reasons = {"fail": checks == "fail", "CHANGES_REQUESTED": review == "CHANGES_REQUESTED", "conflict": conflicts}
    return [name for name, applies in reasons.items() if applies]


def _pr(ref, url, state, checks, review, conflicts, **shown):
    """One PR as the record keeps it, or {} for an answer that names none."""
    found = PR_REPO.search(url or "")
    if not found:
        return {}
    state = state if state in ("MERGED", "CLOSED") else "OPEN"
    return {
        "url": url, "repo": found.group(1), "number": int(found.group(2)), "ref": ref, "state": state,
        "checks": checks, "text": _summary(ref, state, checks, review),
        "needs": _needs(checks, review, conflicts) if state == "OPEN" else [], "at": time.time(),
        "review": review or None, **shown,
    }


def pr_from_github(data):
    checks = _checks_from_github(data.get("statusCheckRollup"))
    conflicts = data.get("mergeable") == "CONFLICTING"
    return _pr(
        f"#{data.get('number')}", data.get("url"), data.get("state"), checks, data.get("reviewDecision"), conflicts,
        title=data.get("title"), draft=data.get("isDraft") is True, merge=data.get("mergeStateStatus"),
        failing=_failed_names(data.get("statusCheckRollup")),
    )


def pr_from_gitlab(data):
    state = {"merged": "MERGED", "closed": "CLOSED"}.get(data.get("state"))
    review = GITLAB_REVIEW.get(data.get("detailed_merge_status"))
    checks = _checks_from_gitlab(data.get("head_pipeline"))
    return _pr(
        f"!{data.get('iid')}", data.get("web_url"), state, checks, review, data.get("has_conflicts") is True,
        title=data.get("title"), draft=data.get("draft") is True,
        merge=GITLAB_MERGE.get(data.get("detailed_merge_status"), "BLOCKED"),
    )


def _ask_json(argv, cwd):
    """The parsed answer of a forge command, None when it failed."""
    done = _run(argv, cwd=cwd, timeout=20)
    try:
        return json.loads(done.stdout) if done is not None and done.returncode == 0 else None
    except ValueError:
        return None


def github_details(cwd, data):
    """`threads` and `parent`, both None when GitHub did not answer."""
    host = data["url"].split("/")[2]
    answer = _ask_json([
        "gh", "api", "graphql", "--hostname", host, "-f", f"query={GITHUB_DETAILS}",
        "-f", f"id={data.get('id')}", "-f", f"base={data.get('baseRefName')}",
    ], cwd)
    try:
        node = answer["data"]["node"]
        threads = sum(1 for thread in node["reviewThreads"]["nodes"] if not thread["isResolved"])
        parents = node["repository"]["pullRequests"]["nodes"]
    except (KeyError, TypeError):
        return {"threads": None, "parent": None}
    return {"threads": threads, "parent": f"#{parents[0]['number']}" if parents else None}


def gitlab_details(cwd, data):
    """As github_details, plus the failed jobs, which a merge request does not name."""
    base, _, number = data["web_url"].partition("/-/merge_requests/")
    host, _, path = base.partition("://")[2].partition("/")
    project = f"projects/{quote(path, safe='')}"

    def ask(endpoint):
        answer = _ask_json(["glab", "api", "--hostname", host, f"{project}/{endpoint}"], cwd)
        return answer if isinstance(answer, list) else None

    discussions = ask(f"merge_requests/{number}/discussions?per_page=100")
    parents = ask(f"merge_requests?state=opened&per_page=1&source_branch={quote(data.get('target_branch') or '', safe='')}")
    pipeline = data.get("head_pipeline") or {}
    failed = pipeline.get("status") in FAILED_PIPELINES and pipeline.get("id")
    jobs = ask(f"pipelines/{pipeline['id']}/jobs?scope[]=failed&per_page=100") if failed else None
    return {
        "threads": None if discussions is None else sum(1 for found in discussions if any(
            note.get("resolvable") and not note.get("resolved") for note in found.get("notes") or [])),
        "parent": f"!{parents[0]['iid']}" if parents else None,
        "failing": list(dict.fromkeys(job["name"] for job in jobs or [] if not job.get("allow_failure"))),
    }


def _ask_forge(cwd, forge, target, repo=()):
    """The PR or MR as a record entry, {} when there is none, None when the forge did not answer."""
    if forge == "github":
        fields = "id,number,url,title,state,isDraft,baseRefName,reviewDecision,statusCheckRollup,mergeable,mergeStateStatus"
        argv, read, missing = ["gh", "pr", "view", target, "--json", fields], pr_from_github, "no pull requests found"
        details = github_details
    else:
        argv, read, missing = ["glab", "mr", "view", target, *repo, "--output", "json"], pr_from_gitlab, "no open merge request"
        details = gitlab_details
    done = _run(argv, cwd=cwd, timeout=20)
    if done is None:
        return None
    if done.returncode != 0:
        return {} if missing in f"{done.stdout}{done.stderr}".lower() else None
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    found = read(data)
    return {**found, **details(cwd, data)} if found and found["state"] == "OPEN" else found


def branch_pr(cwd, branch):
    remote = _git(cwd, "remote", "get-url", "origin")
    if not remote:
        return None
    return _ask_forge(cwd, "github" if "github" in remote else "gitlab", branch)


def url_pr(cwd, url):
    project, _, number = url.partition("/-/merge_requests/")
    if number:
        return _ask_forge(cwd, "gitlab", number, ("--repo", project))
    return _ask_forge(cwd, "github", url)


def poll_prs(cwd, record, branch=None, ticket_dir=None):
    """Refresh a record: the branch's own PR, and for a ticket every PR it lists or was seen with.

    The ticket names its PRs only once a skill records them, so the branch covers the time before.
    A PR another session read moments ago is left alone, and one the forge did not answer for
    keeps its last reading until the TTL.
    """
    path = _state_path("record", record)
    known = _section(_load(path), "prs")
    listed = _listed_prs({"dir": ticket_dir}) if ticket_dir else []
    fresh, dropped = {}, set()
    own = branch_pr(cwd, branch) if branch else {}
    if own:
        fresh[own["url"]] = own
    if ticket_dir is None:
        # The record is the branch's alone, so an answer replaces whatever PR it had before.
        dropped = set() if own is None else set(known) - set(fresh)
    else:
        now, recent = time.time(), (_number("prRefreshSeconds") or 0) / 2
        for url in dict.fromkeys([*listed, *known]):
            last = known.get(url)
            if url in fresh or (last and now - float(last.get("at") or 0) < recent):
                continue
            if last and last.get("state") == "MERGED":
                fresh[url] = {**last, "at": now}
                continue
            answer = url_pr(cwd, url)
            if answer:
                fresh[url] = answer
            if answer is not None and url not in listed and answer.get("state") not in ("OPEN", "MERGED"):
                dropped.add(url)
    # Read again: a session on the ticket's other repository may have written while the forge answered.
    merged = {**_section(_load(path), "prs"), **fresh}
    _save(path, {"prs": {url: pr for url, pr in merged.items() if url not in dropped}})


def _usage_path():
    return os.path.join(cache_dir(), "usage.json")


def record_usage(rate_limits):
    """Keep the account's usage windows where herdr's tab bar command can read them."""
    if not _inside() or not isinstance(rate_limits, dict):
        return
    windows = {}
    for key in ("five_hour", "seven_day"):
        window = rate_limits.get(key)
        if isinstance(window, dict) and isinstance(window.get("used_percentage"), (int, float)):
            windows[key] = {"pct": round(window["used_percentage"]), "resets_at": window.get("resets_at")}
    if windows and _load(_usage_path()) != windows:
        _save(_usage_path(), windows)


def usage_text(now=None):
    """`usage 5h 9% 7d 1%`, dropping a window whose reset has passed: its reading is stale."""
    now = time.time() if now is None else now
    windows = _load(_usage_path())
    parts = []
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        window = windows.get(key)
        if not isinstance(window, dict):
            continue
        resets = window.get("resets_at")
        if isinstance(resets, (int, float)) and resets <= now:
            continue
        parts.append(f"{label} {window.get('pct')}%")
    return "usage " + " ".join(parts) if parts else ""


def claude_last_prompt(session_id):
    label = _text(LABELS, "lastPrompt")
    if not label or not isinstance(session_id, str) or not session_id:
        return ""
    at = _load(_state_path("claude-prompt", session_id)).get("at")
    return f"{label} {time.strftime('%Y-%m-%d %H:%M', time.localtime(at))}" if isinstance(at, (int, float)) else ""


def report_last_prompt(text, ctx=None):
    ctx = ctx or _inside()
    name = token("lastPrompt")
    if ctx and name:
        # Claude's lifecycle hooks can run while its status line writes the other pane tokens.
        patch_tokens(ctx, "pane", ctx["pane"], {name: text}, cache_kind="last-prompt")


def claude_prompt_hook(event, session_id):
    if event == "SessionEnd":
        report_last_prompt("")
        return
    if not isinstance(session_id, str) or not session_id:
        return
    if event == "UserPromptSubmit":
        _save(_state_path("claude-prompt", session_id), {"at": time.time()})
    report_last_prompt(claude_last_prompt(session_id))


def hook(payload):
    """Name what a blocked agent waits on, as the label herdr shows for the blocked state.

    A state label only renders while herdr reads the agent as blocked, so it needs no clearing
    when the agent resumes. Stop clears it anyway, once per turn and only when one is set, so
    a later block with no hook behind it never shows a stale reason.
    """
    if not isinstance(payload, dict):
        return
    event = payload.get("hook_event_name")
    if event in ("UserPromptSubmit", "SessionStart", "SessionEnd"):
        claude_prompt_hook(event, payload.get("session_id"))
        return
    ctx = _inside()
    if not ctx or not ctx["pane"]:
        return
    if event == "PermissionRequest":
        reason = payload.get("tool_name")
    elif event == "Notification" and payload.get("notification_type") in INPUT_NOTIFICATIONS:
        reason = _text(WAITING, "input")
    elif event in ("Stop", "Interrupt"):
        reason = None
    else:
        return
    path = _state_path("label", ctx["pane"])
    labelled = _load(path).get("server") == ctx["server"]
    args = _metadata_args(ctx, "pane", ctx["pane"])
    if isinstance(reason, str) and reason:
        prefix = _text(WAITING, "prefix")
        text = f"{prefix}: {reason}" if prefix else reason
        if _herdr(ctx, [*args, "--state-label", f"blocked={text}"]):
            _save(path, {"server": ctx["server"]})
    elif labelled and _herdr(ctx, [*args, "--clear-state-labels"]):
        try:
            os.remove(path)
        except OSError:
            pass


def main(argv):
    parser = argparse.ArgumentParser(prog="herdr-sidebar")
    sub = parser.add_subparsers(dest="command")
    report = sub.add_parser("report")
    report.add_argument("--cwd", required=True)
    report.add_argument("--context-pct", type=float)
    report.add_argument("--last-prompt")
    sub.add_parser("clear-last-prompt")
    pr = sub.add_parser("pr")
    pr.add_argument("--cwd", required=True)
    pr.add_argument("--record", required=True)
    pr.add_argument("--branch")
    pr.add_argument("--ticket-dir")
    show = sub.add_parser("show")
    show.add_argument("--cwd", required=True)
    sub.add_parser("usage")
    sub.add_parser("hook")
    # A hook is registered as the bare script, so no subcommand means a hook payload on stdin.
    args = parser.parse_args(argv or ["hook"])

    if args.command == "report":
        print(json.dumps(report_agent(args.cwd, args.context_pct, args.last_prompt)))
    elif args.command == "show":
        print(json.dumps(session_view(args.cwd)))
    elif args.command == "clear-last-prompt":
        report_last_prompt("")
    elif args.command == "pr":
        poll_prs(args.cwd, args.record, args.branch, args.ticket_dir)
    elif args.command == "usage":
        text = usage_text()
        if text:
            print(text)
    elif args.command == "hook":
        try:
            payload = json.load(sys.stdin)
        except ValueError:
            payload = None
        hook(payload)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:  # a sidebar is never worth a failing hook or footer
        sys.exit(0)

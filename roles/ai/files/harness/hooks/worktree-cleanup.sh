#!/usr/bin/env python3
# vim: ft=python
# Kept as .sh like every hook beside it; the shebang selects Python.
"""worktree-cleanup.sh - SessionStart hook: removes ticket worktrees whose branch has landed.

The work bundle builds each ticket in <main-checkout>/.worktrees/<name>, created by its
new-worktree.sh or wt add --nested, which record the main checkout in the registry
read here. The repo the
session starts in is checked too. A tree is removed only when all of these hold, so any
doubt keeps it:

    its branch moved since it was created    a fresh branch is in the default branch too
    the branch is in the default branch      merged, or squash-merged as one equal commit
    git status shows nothing                 uncommitted work is never discarded
    no file changed for QUIET_MINUTES        another live session may be using it
    it is not locked, nor the tree this session runs in

A session start waits for its hooks and fetching every registered repo takes seconds, so
the hook forks and returns at once, and the child works with every stream closed. Each
removal is appended to cleanup.log beside the registry, and a herdr workspace open on a
removed tree is closed with it. Always exits 0.
WORKTREE_CLEANUP_DISABLE=1 turns it off; --foreground runs it in place, for tests.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

QUIET_MINUTES = 30
HERDR_TIMEOUT_SECONDS = 5
WORKTREES_DIR = ".worktrees"
SKIPPED_DIRS = {".git", "node_modules"}
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "worktrees"
REGISTRY = STATE / "repos"
LOG = STATE / "cleanup.log"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def out(repo, *args):
    """git's stdout, stripped, or None when the command failed."""
    result = git(repo, *args)
    return result.stdout.strip() if result.returncode == 0 else None


def real(path):
    return Path(os.path.realpath(path))


def main_checkout(path):
    common = out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or Path(common).name != ".git":
        return None
    return real(Path(common).parent)


def repos(cwd):
    found = []
    own = main_checkout(cwd)
    if own:
        found.append(own)
    try:
        lines = REGISTRY.read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        if line and (Path(line) / ".git").is_dir() and real(line) not in found:
            found.append(real(line))
    return found


def worktrees(main):
    """(path, branch, locked) for every linked tree under <main>/.worktrees/."""
    root = main / WORKTREES_DIR
    for block in (out(main, "worktree", "list", "--porcelain") or "").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        if "worktree" not in fields:
            continue
        path = real(fields["worktree"])
        if path.parent == root:
            yield path, fields.get("branch", "").removeprefix("refs/heads/"), "locked" in fields


def moved_since_created(main, branch):
    entries = out(main, "reflog", "show", "--format=%H", f"refs/heads/{branch}")
    return bool(entries) and len(entries.splitlines()) > 1


def landed(main, branch, default):
    if git(main, "merge-base", "--is-ancestor", branch, default).returncode == 0:
        return True
    base = out(main, "merge-base", default, branch)
    tree = out(main, "rev-parse", f"{branch}^{{tree}}")
    if not base or not tree:
        return False
    probe = out(main, "commit-tree", tree, "-p", base, "-m", "worktree-cleanup probe")
    verdict = probe and out(main, "cherry", default, probe)
    return bool(verdict) and verdict.startswith("-")


def touched_since(path, cutoff):
    for directory, subdirs, files in os.walk(path):
        subdirs[:] = [d for d in subdirs if d not in SKIPPED_DIRS]
        for name in files:
            try:
                if os.lstat(os.path.join(directory, name)).st_mtime > cutoff:
                    return True
            except OSError:
                continue
    return False


def herdr_workspaces(main):
    """{tree path: open herdr workspace id}, empty when herdr is missing or not running."""
    if not shutil.which("herdr"):
        return {}
    try:
        result = subprocess.run(
            ["herdr", "worktree", "list", "--json", "--cwd", str(main)],
            capture_output=True, text=True, timeout=HERDR_TIMEOUT_SECONDS,
        )
        listing = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    found, pending = {}, [listing]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if isinstance(node.get("path"), str) and node.get("open_workspace_id"):
                found[real(node["path"])] = node["open_workspace_id"]
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    return found


def close_workspace(workspace):
    try:
        subprocess.run(
            ["herdr", "workspace", "close", workspace],
            capture_output=True, timeout=HERDR_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def log(line):
    STATE.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{datetime.now().isoformat(timespec='seconds')} {line}\n")


def clean(main, own):
    if git(main, "fetch", "--quiet", "--prune", "origin").returncode != 0:
        return
    default = out(main, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if not default:
        return
    cutoff = time.time() - QUIET_MINUTES * 60
    workspaces = None
    for path, branch, locked in list(worktrees(main)):
        if locked or not branch or path == own:
            continue
        if not moved_since_created(main, branch) or not landed(main, branch, default):
            continue
        if out(path, "status", "--porcelain") != "" or touched_since(path, cutoff):
            continue
        if workspaces is None:
            workspaces = herdr_workspaces(main)
        if git(main, "worktree", "remove", str(path)).returncode != 0:
            continue
        git(main, "branch", "-D", branch)
        log(f"removed {path} ({branch} landed on {default})")
        if path in workspaces:
            close_workspace(workspaces[path])
            log(f"closed herdr workspace {workspaces[path]} for {path}")
    git(main, "worktree", "prune")


def run(cwd):
    top = out(cwd, "rev-parse", "--show-toplevel")
    own = real(top) if top else None
    for main in repos(cwd):
        try:
            clean(main, own)
        except Exception as error:  # one broken repo must not stop the rest
            log(f"skipped {main}: {error}")


def main():
    if os.environ.get("WORKTREE_CLEANUP_DISABLE"):
        return 0
    cwd = os.getcwd()
    if sys.argv[1:] == ["--foreground"]:
        run(cwd)
        return 0
    if os.fork():
        return 0
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    try:
        run(cwd)
    finally:
        os._exit(0)


if __name__ == "__main__":
    sys.exit(main())

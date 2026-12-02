"""`worktree-cleanup.sh` removes ticket worktrees whose branch has landed, and nothing else.

Each case builds a bare origin, a main checkout with a worktree under .worktrees/, and
lands (or does not land) the branch from a second clone, the way a merged PR would.
A worktree is aged past the quiet window by rewinding its files' mtimes, since a real
one would otherwise always look in use. Runs with --foreground so it does not fork.
"""

import os
import subprocess
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "worktree-cleanup.sh"
HOUR = 3600


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def world(tmp_path, monkeypatch):
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("WORKTREE_CLEANUP_DISABLE", raising=False)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--quiet", "--bare", str(origin))
    upstream = tmp_path / "upstream"
    git(tmp_path, "clone", "--quiet", str(origin), str(upstream))
    (upstream / "README.md").write_text("seed\n")
    git(upstream, "add", "README.md")
    git(upstream, "commit", "--quiet", "-m", "seed")
    git(upstream, "push", "--quiet", "origin", "main")
    main = tmp_path / "product"
    git(tmp_path, "clone", "--quiet", str(origin), str(main))
    return {"tmp": tmp_path, "upstream": upstream, "main": Path(os.path.realpath(main))}


def tree(world, name, commit=True, push=True):
    path = world["main"] / ".worktrees" / name
    branch = f"feature/{name}"
    git(world["main"], "worktree", "add", "--quiet", "--no-track", "-b", branch, str(path), "origin/main")
    if commit:
        (path / f"{name}.txt").write_text(name + "\n")
        git(path, "add", ".")
        git(path, "commit", "--quiet", "-m", name)
    if push:
        git(path, "push", "--quiet", "-u", "origin", branch)
    return path, branch


def land(world, branch, squash=False):
    upstream = world["upstream"]
    git(upstream, "fetch", "--quiet", "origin")
    if squash:
        git(upstream, "merge", "--quiet", "--squash", f"origin/{branch}")
        git(upstream, "commit", "--quiet", "-m", f"squash {branch}")
    else:
        git(upstream, "merge", "--quiet", "--no-ff", "-m", f"merge {branch}", f"origin/{branch}")
    git(upstream, "push", "--quiet", "origin", "main")


def age(path):
    past = time.time() - HOUR
    for directory, _, files in os.walk(path):
        for name in files:
            os.utime(os.path.join(directory, name), (past, past), follow_symlinks=False)


def run(cwd):
    subprocess.run([str(HOOK), "--foreground"], cwd=cwd, check=True, capture_output=True)


def branches(world):
    return git(world["main"], "branch", "--format=%(refname:short)").splitlines()


@pytest.mark.parametrize("squash", [False, True], ids=["merged", "squash-merged"])
def test_a_landed_quiet_clean_tree_is_removed_with_its_branch(world, squash):
    path, branch = tree(world, "t-001")
    land(world, branch, squash=squash)
    age(path)

    run(world["main"])

    assert not path.exists()
    assert branch not in branches(world)
    log = (world["tmp"] / "state" / "worktrees" / "cleanup.log").read_text()
    assert str(path) in log


def test_an_unlanded_branch_is_kept(world):
    path, _ = tree(world, "t-002")
    age(path)

    run(world["main"])

    assert path.exists()


def test_a_fresh_branch_with_no_commits_is_kept(world):
    path, _ = tree(world, "t-003", commit=False, push=False)
    age(path)

    run(world["main"])

    assert path.exists()


def test_a_dirty_tree_is_kept(world):
    path, branch = tree(world, "t-004")
    land(world, branch)
    (path / "scratch.txt").write_text("unsaved\n")
    age(path)

    run(world["main"])

    assert path.exists()


def test_a_recently_touched_tree_is_kept(world):
    path, branch = tree(world, "t-005")
    land(world, branch)

    run(world["main"])

    assert path.exists()


def test_the_tree_the_session_runs_in_is_kept(world):
    path, branch = tree(world, "t-006")
    land(world, branch)
    age(path)

    run(path)

    assert path.exists()


def test_a_registered_repo_is_cleaned_from_any_directory(world):
    path, branch = tree(world, "t-007")
    land(world, branch)
    age(path)
    registry = world["tmp"] / "state" / "worktrees" / "repos"
    registry.parent.mkdir(parents=True)
    registry.write_text(f"{world['main']}\n{world['tmp'] / 'gone'}\n")
    elsewhere = world["tmp"] / "elsewhere"
    elsewhere.mkdir()

    run(elsewhere)

    assert not path.exists()


def test_a_tree_outside_the_worktrees_directory_is_kept(world):
    path = world["tmp"] / "sibling"
    branch = "feature/sibling"
    git(world["main"], "worktree", "add", "--quiet", "--no-track", "-b", branch, str(path), "origin/main")
    (path / "s.txt").write_text("s\n")
    git(path, "add", ".")
    git(path, "commit", "--quiet", "-m", "s")
    git(path, "push", "--quiet", "-u", "origin", branch)
    land(world, branch)
    age(path)

    run(world["main"])

    assert path.exists()


def test_disabled_does_nothing(world, monkeypatch):
    path, branch = tree(world, "t-008")
    land(world, branch)
    age(path)
    monkeypatch.setenv("WORKTREE_CLEANUP_DISABLE", "1")

    run(world["main"])

    assert path.exists()

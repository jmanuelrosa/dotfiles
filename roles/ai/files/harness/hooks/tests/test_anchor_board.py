"""The two harnesses publish independent, expiring leases to one local board."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BOARD = Path(__file__).resolve().parents[1] / "anchor-board.sh"


@pytest.fixture
def board(tmp_path):
    def run(*args, check=True, row=None):
        return subprocess.run(
            [sys.executable, str(BOARD), *args],
            env={**os.environ, "XDG_CACHE_HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            input=json.dumps(row) if row is not None else None,
            check=check,
        )

    return run


def publish(board, harness, session, **row):
    board("publish", harness, session, row={"project": "dotfiles", "status": "idle", **row})


def listing(board):
    return json.loads(board("list").stdout)


def test_sessions_from_both_harnesses_share_the_board_without_overwriting(board):
    publish(board, "pi", "same-id", goal="Port the commands", next="Write the test")
    publish(board, "claude", "same-id", goal="Review the port", status="waiting")

    rows = listing(board)
    assert [(row["harness"], row["goal"]) for row in rows] == [
        ("claude", "Review the port"),
        ("pi", "Port the commands"),
    ]
    assert rows[1]["next"] == "Write the test"

    board("remove", "claude", "same-id")
    assert [row["harness"] for row in listing(board)] == ["pi"]


def test_a_heartbeat_does_not_move_an_older_session_to_the_front(board):
    publish(board, "pi", "older", activityAt=1_000)
    publish(board, "claude", "newer", activityAt=2_000)
    publish(board, "pi", "older", activityAt=1_000)

    assert [row["id"] for row in listing(board)] == ["newer", "older"]


def test_abandoned_sessions_expire_and_corrupt_entries_do_not_break_listing(board, tmp_path):
    publish(board, "pi", "abandoned")
    (lease,) = tmp_path.rglob("*.json")
    os.utime(lease, (0, 0))
    publish(board, "claude", "open")
    lease.with_name("pi-corrupt.json").write_text("not JSON")

    assert [row["harness"] for row in listing(board)] == ["claude"]


def test_only_board_labels_are_stored_in_a_private_lease(board, tmp_path):
    publish(board, "pi", "private", goal="\x1b[2JAdd a test", cwd="/private/worktree")
    (lease,) = tmp_path.rglob("*.json")
    assert lease.stat().st_mode & 0o777 == 0o600
    assert lease.parent.stat().st_mode & 0o777 == 0o700
    assert "cwd" not in json.loads(lease.read_text())
    assert "\x1b" not in listing(board)[0]["goal"]


def test_invalid_session_cannot_write_outside_its_lease_directory(board, tmp_path):
    result = board("publish", "pi", "../escaped", row={}, check=False)
    assert result.returncode != 0
    assert not list(tmp_path.rglob("*.json"))

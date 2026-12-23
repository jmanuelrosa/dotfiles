#!/usr/bin/env python3
"""Exchange live board rows between the local Claude and Pi sessions."""

import argparse
import json
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path

HARNESSES = ("claude", "pi")
ATTENTION = {"waiting": 0, "busy": 1, "idle": 2}
FIELDS = ("project", "branch", "ticket", "goal", "next")
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
LEASE_SECONDS = 180
MAX_LABEL_LENGTH = 200
MAX_ROW_SIZE = 16_384


def clean(row):
    if not isinstance(row, dict) or not isinstance(row.get("status"), str) or row["status"] not in ATTENTION:
        raise ValueError("Invalid board status")
    labels = {
        key: CONTROLS.sub("", row[key])[:MAX_LABEL_LENGTH]
        for key in FIELDS
        if isinstance(row.get(key), str) and row[key]
    }
    activity = row.get("activityAt")
    return {"status": row["status"], "activityAt": activity if type(activity) is int else None, **labels}


def publish(path, row):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        pending = Path(handle.name)
        try:
            json.dump(row, handle)
            handle.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def listing(directory):
    now = time.time()
    rows = []
    for path in directory.glob("*.json"):
        harness, _, session = path.stem.partition("-")
        if harness not in HARNESSES or not SESSION_ID.fullmatch(session) or path.is_symlink():
            continue
        try:
            with path.open(encoding="utf-8") as handle:
                updated = os.fstat(handle.fileno()).st_mtime
                if now - updated > LEASE_SECONDS:
                    continue
                row = clean(json.loads(handle.read(MAX_ROW_SIZE)))
        except (OSError, ValueError):
            continue
        row["updatedAt"] = row.pop("activityAt") or int(updated * 1000)
        rows.append({**row, "harness": harness, "id": session})
    return sorted(rows, key=lambda row: (ATTENTION[row["status"]], -row["updatedAt"], row["harness"], row["id"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    for action in ("publish", "remove"):
        command = commands.add_parser(action)
        command.add_argument("harness", choices=HARNESSES)
        command.add_argument("session")

    args = parser.parse_args()

    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    directory = cache / "dotfiles-anchor-board"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        parser.error("The board cache must be a private directory owned by the current user")

    if args.action == "list":
        print(json.dumps(listing(directory)))
        return
    if not SESSION_ID.fullmatch(args.session):
        parser.error("Invalid session identifier")
    path = directory / f"{args.harness}-{args.session}.json"
    if args.action == "remove":
        path.unlink(missing_ok=True)
    else:
        try:
            row = clean(json.loads(sys.stdin.read(MAX_ROW_SIZE)))
        except ValueError as error:
            parser.error(str(error))
        publish(path, row)


if __name__ == "__main__":
    main()

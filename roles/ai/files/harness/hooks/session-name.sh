#!/usr/bin/env python3
# vim: ft=python
# Kept as .sh like every hook beside it; the shebang selects Python.
"""session-name.sh: UserPromptSubmit hook that names a Claude session after its first prompt.

Claude Code titles every session from its first prompt, and that title is what the terminal
tab and herdr's sidebar show. The session itself keeps a default name, the directory plus a
random suffix, until someone renames it. This promotes the generated title to the name.

The title is written while the first prompt runs, after this hook has already answered for
it, so the name lands with the second prompt. Generating one here instead would hold up the
first prompt for a model call that Claude Code is about to make anyway.

`session_title` is in the payload once a session has a name, so a name given with `--name`
or `/rename` is never replaced. Fail-open: no title yet, or an unreadable transcript, means
no output.
"""
import json
import sys


def generated_title(transcript_path):
    """The last title Claude Code generated: accepting a plan writes a newer one."""
    title = None
    with open(transcript_path, encoding="utf-8") as fh:
        for line in fh:
            if '"ai-title"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("type") == "ai-title":
                title = entry.get("aiTitle") or title
    return title if isinstance(title, str) else None


def main():
    try:
        payload = json.load(sys.stdin)
        if payload.get("session_title"):
            return
        title = generated_title(payload["transcript_path"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    if title:
        print(json.dumps({
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "sessionTitle": title},
        }))


if __name__ == "__main__":
    main()

# Session title

## Why it exists

Claude Code titles every session from its first prompt, while pi leaves a session unnamed until `/name`.
An unnamed session is an ID in the resume hint and just the directory in herdr's sidebar.

## What it does

When the first turn of an unnamed session completes, its first prompt is sent to the model `haiku` redirects to in `roles/ai/files/harness/adapters/pi/model-routing.json`, and the short title it returns becomes the session name.
The request runs in the background, so the session never waits for it.

- A name set with `--name` or `/name` is never replaced, including one set while the request is out.
- A failed request shows a warning and leaves the session unnamed. It is not retried, matching Claude's half.
- Only interactive sessions are named, so print mode and subagents make no extra request.

Claude's half is `hooks/session-name.sh`, a Stop hook that asks `claude -p` on haiku for the title and writes the same `custom-title` record `/rename` writes.

## Why not a package

Several npm packages do this, but the ones checked in December 2026 had under 1,000 downloads a week, and each would see the first prompt of every session.
Pi's own `setSessionName` and model registry cover it in one file.

## Verification

Naming, the cases that must leave a name alone, and failure handling are covered by `lib/python/tests/test_pi_cc_session_title.py`.

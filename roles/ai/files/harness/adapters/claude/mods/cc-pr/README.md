# cc-pr

A Claude Code mod that says when a PR of this session's ticket needs you.
The status line already lists the ticket's PRs, so this band stays hidden until one of them is blocked on its author.

## What it shows

`pr    api#3037 checks failed` above the prompt, in magenta, the colour every mod keeps for "waiting on you".
It appears for failed checks, requested changes and merge conflicts, and goes away once the PR moves on.

## How it works

Every 30 seconds it runs `~/.claude/hooks/herdr-sidebar.sh show`, which reads the ticket's PR record without touching the forge.
The record is shared by every session on the ticket, so a PR opened from Pi shows here too.
Pi has the same band, drawn by its `statusline` extension from the same script.

## Limits

- The records are filled only inside herdr, by the status line and Pi's footer. Outside it the band stays hidden.

## How it is verified

- `claude plugin validate .` and `claude plugin test .`: the hidden state, the refresh while idle, and a failing reporter.
- What counts as waiting on you is covered by `roles/ai/files/harness/hooks/tests/test_herdr_sidebar.py`.

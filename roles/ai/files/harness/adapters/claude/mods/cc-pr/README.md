# cc-pr

A Claude Code mod that says when a PR of this session's ticket needs you, and shows where each of them stands.
The status line already lists the ticket's PRs, so the band stays hidden until one of them is blocked on its author.

## What it shows

`pr    api#3037 checks failed` above the prompt, in magenta, the colour every mod keeps for "waiting on you".
It appears for failed checks, requested changes and merge conflicts, and goes away once the PR moves on.

`/prs` toggles a pane with one block per PR, the ones waiting on you first:

- its repository and number, title and link
- the next step, such as `fix CI`, `waiting for reviewer` or `ready to merge`
- CI with the names of the failed checks, the review decision, the open threads and the merge state
- the latest local review round (`reviews/R<n>/round.md`), for tickets of the work bundle
- whether it is a draft or stacked on another open PR
- how old the reading is, in yellow once several refreshes were missed

The pane docks beside the chat in a wide fullscreen terminal and sits above the prompt otherwise.
It adds nothing to the conversation, so it costs no tokens.

## How it works

Every 30 seconds it runs `~/.claude/hooks/herdr-sidebar.sh show`, which reads the ticket's PR record without touching the forge.
The record is shared by every session on the ticket, so a PR opened from Pi shows here too.
Pi has the same band, drawn by its `statusline` extension from the same script, but no pane.
The next step and its wording come from the script and `statusline.json`; the mod only draws them.

## Limits

- The records are filled only inside herdr, by the status line and Pi's footer. Outside it the band stays hidden and the pane says so.
- A thread count the forge did not answer for shows as `unknown`, and such a PR is never called ready to merge.
- Only the first 100 review threads of a PR are counted.

## How it is verified

- `claude plugin validate .` and `claude plugin test .`: the hidden state, the refresh while idle, a failing reporter, and the pane.
- What counts as waiting on you, and the next step, are covered by `roles/ai/files/harness/hooks/tests/test_herdr_sidebar.py`.

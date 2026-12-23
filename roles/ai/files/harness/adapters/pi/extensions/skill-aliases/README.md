# Skill aliases

## Why it exists

Pi reserves `/skill:<name>` for skills, while the shared workflow also uses the shorter Claude Code commands `/commit`, `/pr` and `/deliver`, plus `/cc-fewer-permission-prompts`, the port of Claude Code's `/fewer-permission-prompts`.
Without real extension commands, those short forms would be sent to the model as ordinary text.

## What it does

`index.ts` registers `/commit`, `/pr`, `/deliver` and `/cc-fewer-permission-prompts`.
The `cc-` prefix keeps the last one from colliding with the Claude Code built-in of the same name.
Each alias forwards its arguments to the corresponding `/skill:<name>` invocation with prompt expansion enabled.
`/commit` and `/cc-fewer-permission-prompts` queue the invocation as a follow-up when the agent is busy.
`/pr` and `/deliver` wait for the agent to finish before looking at the evidence.
If a check failed, went stale or did not run, Pi asks **Ship anyway?**.
Only an explicit yes dispatches the skill in that case; no, cancel or an unavailable UI stops the alias.
The skills still ask for their own approvals, and direct `/skill:*` or model invocations do not pass through this alias check.

## Proof

`/proof` and the proof widget show the checks Pi observed, including any expected checks discovered from the current worktree's `Makefile` and `package.json`.
The extension shares check recognition with Claude Code's `cc-proof`.
A check passes only with a matched Pi Bash result reporting a structured exit code of zero and no tool error.
A successful Pi write or edit inside the worktree makes earlier checks stale, including checks that started before the change was recorded but finished afterward.
The latest started run of each check with a result wins, even if calls finish out of order.

The extension stores only check names, outcomes and ordering in session metadata, not commands, paths or output.
It restores evidence on resume and uses the whole session timeline when navigating the conversation tree, since navigation does not rewind files.

## Limits

Proof recognizes simple foreground commands, not shell chains, pipelines, background jobs or other shell expressions whose exit status cannot prove that a check passed.
It does not count denied calls or Cursor display replays.
Native Cursor tools, terminal commands, shell-based edits, and other out-of-band work are invisible to the ledger.
Proof reports observed runs, not test coverage or proof that the worktree has not changed outside Pi.

## Verification

`lib/python/tests/test_pi_skill_aliases.py` exercises argument forwarding, shipping decisions, session restoration and false-green cases using Node, and checks that Pi can load the extension through its directory link.

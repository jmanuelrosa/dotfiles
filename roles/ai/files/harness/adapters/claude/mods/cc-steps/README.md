# cc-steps

A Claude Code mod that collects the steps the sandbox or a permission rule left for you.
Work often stops one step short (a denied force-push, a branch delete, a write outside the sandbox), and with several sessions open those steps are easy to lose.

## What it does

- Watches Bash and file-edit calls, the ones REPL scripts and subagents make included, and records a step when a call is refused by a rule or by auto mode, or fails on a sandbox refusal (`Operation not permitted`).
  You declining a prompt is a decision, so it records nothing.
- **The band** shows `you  2 steps waiting  /steps` in magenta, the colour every mod keeps for "waiting on you", while this session has any.
- **`/steps`** lists the steps of every session, this one first: the commands as a fish block starting with `cd` into the session's folder (a command fish would read differently runs through `bash -c`), then why each was refused, then the edits to make by hand.
- **`/steps clear`** empties this session's list once you have run them.

Steps are kept per session in the mod's own store, which every local session shares, and pruned after seven days untouched.

## Limits

- A refusal Claude then works around is still listed; clear it when it no longer matters.
- Only Bash and the edit tools are watched.

## How it is verified

- `claude plugin validate .` and `claude plugin test .`: what counts as a step, the fish rendering, deduplication, the band, the cross-session list and `clear`.

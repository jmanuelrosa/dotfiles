# cc-proof

A Claude Code mod that records which checks really ran since the last edit.
A summary written at the end of a task says what the model remembers running; this ledger is built from the commands themselves, so "tests green, browser not checked" is visible before shipping rather than after.

## What it does

- Watches every Bash call, the ones REPL scripts and subagents make included, and records each check it runs (tests, typecheck, lint, build, e2e, prepush) with whether it passed.
  The checks are recognised by command (`pnpm test`, `pytest`, `make lint`, `npx playwright test`, ...), so it works in any repository.
- Reads the project's `package.json` scripts and `Makefile` targets at session start, so a check the project defines but nobody ran shows as `not run`.
- Marks a check stale when a file inside the project is edited after it ran.
  Edits outside the project (plans, memory, scratch) change nothing.
- **The band** above the prompt, grouped by state, worst first: `proof  ✗ build  stale: lint  not run: e2e  ✓ tests`.
- **`/deliver` and `/pr`** are held with a question when, since the last edit, a check failed, went stale or never ran: "Ship anyway" goes on, anything else stops the skill.
  Either way the skill's model reads the ledger beside the prompt, so the PR's verification section starts from fact.
- **`/proof`** prints the ledger as a Markdown list for a PR body.

## Limits

- A command that runs several checks (`pnpm build && pnpm test`) gives them all its one exit status.
- A Bash call sent to the background records nothing, since its result comes before it finishes.
- Edits made by shell commands (`sed -i`, a formatter) are not seen as edits.

## How it is verified

- `claude plugin validate .` and `claude plugin test .`: command recognition, the project's defined checks, staleness, background runs, the `/deliver` hold in both directions, and `/proof`.
- By hand: `claude --plugin-dir .`, edit a file, run a test, then `/deliver`.

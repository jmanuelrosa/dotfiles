# cc-anchor

A Claude Code mod for working in several sessions at once.
Coming back to a tab, the question is rarely where it is (the status line says that) but what it was for and what was next.

## What it shows

- **The band** above the prompt: the ticket and the goal, then `next ›` and the next step in bold on a row of its own.
  The ticket comes from a `<type>/<TICKET>-<slug>` branch, and the goal from its slug, or from the session's first prompt on a branch without one.
- **`/anchor <goal>`** replaces the goal; bare, it shows the current one.
- **`/next <step>`** notes the next step; bare, it clears it.
- **`/board`** toggles a pane listing open Claude and Pi sessions, the ones waiting on you first, then the ones working, each with its project, branch, goal, next step and last activity.
- **A notification** naming the ticket when a turn that ran 30 seconds or more ends or stops for a permission prompt; shorter turns were watched, so they raise none.
- **A reminder**, once, when the session has waited on you for three minutes (a question, a permission prompt), so a question asked while you were in another tab is not left to time out.

## What it owns

One JSON entry per session in the mod's own `$.store`, shared by its local Claude sessions.
An entry is marked ended on exit and deleted once it has been untouched for seven days.
Open terminal sessions also publish an expiring row through `~/.claude/hooks/anchor-board.sh` to a private per-user cache shared with Pi.
If the shared helper is unavailable, the board falls back to the Claude-only store.
After `/clear` the anchor moves to the session that follows in the same directory.

## How it is verified

- `claude plugin validate .` for the manifest and the static checks on `hooks/register.js`.
- `claude plugin test .` runs `hooks/*.test.ts` headless: the branch parsing, the band, both commands, the board order, the notification threshold, the reminder and the `/clear` carry-over.
- By hand: `claude --plugin-dir .` hot-reloads on save.

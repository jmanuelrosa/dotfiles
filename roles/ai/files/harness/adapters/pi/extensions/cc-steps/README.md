# cc-steps

- `/steps` lists hard policy refusals on the active Pi session branch in order, with a UTC timestamp, a fixed tool or permission-surface label, and the decision source.
- `/steps clear` appends a reset to that branch's view. It does not delete or rewrite history, and branches that do not contain the reset still show their earlier entries.

The widget shows the count since the last reset and is hidden when that count is zero.
The report and widget rebuild from session history and stay out of model requests.
The extension neither runs nor retries tools. It adds no commands, paths, output, or free-form reasons to the report or session entries.

The report covers intentional PreToolUse hook denials from this repo's Pi guardrails and `permissions:decision` events with `result: "deny"` and `resolution: "policy_deny"` from the pinned `@gotgenes/pi-permission-system@55.0.0`.
It does not cover user declines, missing approval UI, automated gate errors, or sandbox failures and generic command results without a typed decision.
It also cannot see tool calls outside Pi's own tool routing.
It is a session aid, not a complete audit log.

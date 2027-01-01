# ai

Installs and configures AI tooling: Claude Code, Pi (`@earendil-works/pi-coding-agent`, brewed as `pi-coding-agent`), ChatGPT desktop and Cursor.
The Codex adapter is still rendered, but its cask and its `HARNESS_ENABLED` entry are commented out, so Codex is neither installed nor linked.

## Layout

Everything the harnesses read lives in `files/harness/`, one self-contained tree that `harness.toml` marks as its root, so nothing in it hops out to the rest of the repo by relative path.

- `AGENTS.md`, `rules/`, `hooks/`, `statusline.json`, `rtk/`: shared by every harness, by symlink.
- `kura/config.json`: kura's machine config. The catalog it reads (standalone skills and agents with their registries, plus seat and product bundles) is the separate [agent-catalog](https://github.com/jmanuelrosa/agent-catalog) repository, not part of this tree.
- `policy/`: permissions, sandbox and hooks, written once in neutral TOML.
- `mcp.json`: user-global MCP server inventory shared across Claude, Pi and Codex without storing credentials.
- `lib/harnessgen/` and `bin/harness-build`: the stdlib-only generator that renders `policy/` into each harness's spelling. Its suites are in `tests/`.
- `adapters/<harness>/`: what only that harness reads, an `adapter.toml` for the knobs the policy has no word for, and `generated/` for the files rendered whole.

`HARNESS_LINKS` in `defaults/main.yml` is the one table of what gets linked where, per harness, and `HARNESS_ENABLED` picks which harnesses a machine gets.
The link tasks read that table generically, and prune any link in a globbed directory that points into this role but whose source is gone.

## The generator

`make harness` renders every file that differs, `make harness-check` names the drift, `make harness-report` lists what each harness cannot carry, and `make harness-apply` merges the policy and shared MCP servers into Codex's own config. `make harness-apply TARGET=claude` merges shared servers into `~/.claude.json`; `CHECK=1` previews either apply.
Claude's `settings.json` is merged key by key rather than written whole, because a running session writes it too, and it cannot be written from inside a Claude session: run `make harness` with none open.

## What it does

- Installs pi-coding-agent, rtk, uv and `jmanuelrosa/tap/kura`, plus casks for ChatGPT, Claude, Claude Code and Cursor, via `BREW_PACKAGES`. Homebrew verifies the Kura release checksum recorded in the formula.
- Installs the draw.io Desktop cask so the `diagram` skill can export `.drawio` sources to SVG and PNG with the `drawio` command. It is used as a headless exporter only: its preferences under `~/Library/Application Support/draw.io/` stay at their defaults and are not tracked.
- Links Cursor's user `settings.json`, `keybindings.json` and the `clg` snippet from `files/cursor/` into `~/Library/Application Support/Cursor/User/` through `AI_APP_LINKS`, kept apart from the harness payload. Edits made in Cursor's settings UI land in the repo. Extensions are not installed by the role.
- Links each enabled harness's files from `HARNESS_LINKS`: `~/.claude/` for Claude Code, `~/.pi/agent/` for Pi, `~/.codex/` for Codex. Kura owns the global skill and agent links. The neutral `AGENTS.md` is Claude's `~/.claude/CLAUDE.md`, Pi's `~/.pi/agent/AGENTS.md` and Codex's `~/.codex/AGENTS.md`.
- Renders the shared `mcp.json` with Pi's Slack OAuth settings into `adapters/pi/generated/mcp.json` and links it to Pi's native `~/.pi/agent/mcp.json`. Claude and Codex receive the shared servers. The draw.io server is the hosted `https://mcp.draw.io/mcp` endpoint, used by the `diagram` skill for draw.io's XML reference and shape search; it needs no sign-in. Figma's `https://mcp.figma.com/mcp` is listed twice, as `figma-work` and `figma-personal`, so each name holds its own Figma login; in Claude they replace the `claude.ai Figma` connector, which a manual entry for the same URL hides, and Pi keeps both disabled because Figma only accepts the MCP clients it has approved. Sign in to each from `/mcp`, switching Figma account in the browser before the second. Notion's existing MCP tool denies remain in force for Claude and Pi. Run `pi mcp list`, sign in with `pi mcp login <server>` as needed, then `/reload` in Pi.
- Claude Code and Pi provision `slack-didomi` and `slack-pentla` as separate OAuth connections to the same Slack MCP endpoint. Codex keeps the existing `slack` entry.
  For an existing installation, close Claude Code and run `make harness-apply TARGET=claude`, then reload Pi with `/reload`.
  Claude adopts matching user-level entries without rewriting them or changing their sign-ins. In each harness, use `/mcp` to sign in to any missing workspace, one at a time, and select the workspace that matches the server name in the browser.
- Runs `harness-build apply` for each enabled harness among Claude and Codex. For Claude it merges the shared MCP servers into `~/.claude.json`. For Codex it merges owned keys and MCP server names into `~/.codex/config.toml` and writes `~/.codex/rules/dotfiles.rules` as a real file. Neither is a link, because Codex writes both locations itself. After a first run, trust the two hooks once in Codex's `/hooks`.
- Loads `@tintinweb/pi-subagents` for explicit `@agent-name <task>` invocation and `/agents` management, using the existing global and project agent roots. `adapters/pi/subagents.json` selects direct mentions, so a new agent receives the typed task without an off-screen model call. Automatic worktree isolation is disabled because the package's cleanup commits with hooks skipped; `/cc-batch` uses manually created, retained worktrees and leaves changes uncommitted.
- Loads `pi-context-view` from Pi's `packages` with its default settings. Run `/reload` after adding it, then `/context` for context usage or `/context injections` to inspect prompts, tool definitions and extension contributions.
- Shows a one-line session recap in both harnesses after you have been away, and on `/recap`. Claude Code has it built in, kept on by `awaySummaryEnabled`. Pi gets it from `@tifan/pi-recap`, which waits five minutes after the agent settles and also shows a recap on resume; `adapters/pi/pi-recap.json` picks its model, and `/recap config` writes back to that file.
- Pi's Cursor models come from the `npm:pi-cursor-sdk` package in `adapters/pi/settings.json`, not from a `cursor` block in `models.json`, which is only for HTTP APIs Pi already speaks. Auth is a Cursor SDK API key saved once with `/login` (or `CURSOR_API_KEY`), then `/cursor-refresh-models` if you logged in after startup. Desktop/CLI login is not reused, and the key stays out of the repo.
- Cursor-backed tool failures only ever show a canned reason (`missing completion`, `aborted`, `SDK run failed`, `run ended during drain`). `pi_debug` and `pi_last_error`, from the shell role's fish functions, launch pi with the package's debug capture on and print the real error back afterward.
- Links `adapters/pi/APPEND_SYSTEM.md` rather than a `SYSTEM.md`, because Pi reads the latter as a *replacement* for its own system prompt.
- Links the extension directories named by `PI_EXTENSIONS` into `~/.pi/agent/extensions/`, where Pi discovers each `index.ts`. Every directory carries a README explaining why it exists, what it owns and how it is verified.
- Gives Pi the same two permission layers Claude has: `adapters/pi/sandbox.json` for `pi-sandbox`, the layer that *contains*, and `adapters/pi/permission-system/config.json` for `@gotgenes/pi-permission-system`, the layer that *decides*. Both are rendered from `policy/`. The permission package is the one `packages` entry pinned to a version, because its breaking releases are fail-closed corrections that `pi update` must not move.
- `statusline.json` holds the values Claude's status line and Pi's footer both render, so a threshold or glyph is written once.
  Both also show the session's ticket and all its PRs, and a band above the prompt when one of them has failed checks, requested changes or conflicts (the `cc-pr` mod in Claude, a widget in Pi).
  In Claude, `/prs` opens a pane with each PR's CI, review, threads, merge state and next step.
  `hooks/herdr-sidebar.sh` keeps one PR record per ticket in `~/.cache/herdr-sidebar`, refreshed every minute while any session on the ticket is open, so a PR delivered from one harness appears in the other.
- Links `adapters/claude/mods/` to `~/.claude/dotfiles-mods`, the local plugin marketplace that `extraKnownMarketplaces` in Claude's `settings.json` names, and enables its mods there. A directory marketplace loads each plugin in place, so an edit reaches the next session or `/reload-plugins` with no reinstall. Each mod carries a README, and its tests run with `claude plugin test <dir>`.
  Both show the last prompt time in local time and publish it to the Herdr agent sidebar.
  Pi reads its active conversation history; Claude records only the submission time per session, so older Claude sessions show nothing until their first prompt after installation.
- `trusted-remotes.json` lists the `host/namespace` remotes whose own lint and typecheck `pre-commit-verify.sh` will run; anywhere else it skips them.
- Runs `herdr integration install` for each enabled harness among Claude and Pi, each only when `herdr integration status` does not report it current, so a herdr upgrade that ships a newer hook reinstalls on the next run.
- Links each tool named in `AI_SCRIPTS` into `~/.local/bin/`, from `files/scripts/<name>/<name>`. Currently that is `skill-drift`, which lists the upstream commits since each pinned skill SHA that touch a vendored skill.
- Installs the `dotfiles.pr-track` launch agent from `templates/pr-track.plist.j2`, which runs the pr-track script from the catalog's `deliver` skill every `PR_TRACK.interval` seconds and logs to `PR_TRACK.log`. It polls only the PRs `/deliver` or `/pr` were told to track and starts the agent that shipped a PR only for events it can act on, inside a scratch worktree. The script then commits, pushes the PR's own branch (never forced, never the base or default branch), replies to bots and drafts replies to teammates, and merges the PR once the host says it can (squash when the repo allows it, otherwise the repo's strategy). It notifies only for judgment calls, stuck runs, requested changes, failed merges, and a PR being merged or closed. That push is the one push outside `/deliver` and `/pr`: the poller runs from launchd, not as an agent tool call, so `git-skill-gate.sh` never sees it, and the agent it starts has no commit or push permission of its own. The plist carries the playbook's `PATH`, because launchd gives a job none of the shell's. The first notification may need allowing for Script Editor in System Settings, Notifications. `prt` in the shell role is the command line for it.
- Links kura's machine config from `files/harness/kura/config.json` to `~/.config/kura/config.json` (Claude Code and Pi are the global harnesses, with Pi's installed subagent extension reading `.pi/agents` in projects), clones the catalog named in `AGENT_CATALOG` to `~/Developer/agent-catalog`, and links `~/.config/kura/catalog` to that clone. The clone is made once and never pulled or reset (`update: false`), because `kura update` edits it in place and those edits are committed from the clone. Then runs `kura sync`, which creates the native skill and agent roots and links every global artifact into them.

### Bumping the catalog pin

`AGENT_CATALOG.commit` is the catalog commit the committed harness renders and this repository's tests are known to match.
CI fetches exactly that commit, never main, so a catalog change reaches dotfiles CI only through a PR that bumps the pin.
That PR re-renders the harness against the new commit in the same change: run `make harness` with `AGENT_CATALOG` pointing at a checkout of it, then `make test`.
Provisioning still clones main for development, but installs the unsandboxed `work-worktree` helper from `AGENT_CATALOG.commit`.
When bumping the commit, verify the helper and refresh `WORK_WORKTREE.checksum` with the SHA-256 of `bundles/work/skills/to-build/scripts/new-worktree.sh` at that commit.

## Kura

If `command -v kura` still prints `~/.local/bin/kura` after provisioning, move the old download out of `PATH` with `mv -n ~/.local/bin/kura ~/.local/bin/kura.pre-homebrew`.
The role leaves that file alone so it doesn't overwrite a user-managed installation.

Skills and standalone agents declare machine roots with `global: true`; their `groups` are descriptive only.
Bundle registry rows carry names and descriptive `groups`, not global policy, and all shipped bundles remain project-scoped.

The role runs `kura sync` on every play, so the global skills and agents always match the catalog.
After editing the catalog clone or a `global` flag between plays, run it by hand, and repair initialized projects with:

```bash
kura sync                              # project global skills and agents into both native harness views
kura converge --all --root ~/Developer # repair the skill views of every initialized project below ~/Developer
```

Codex is not a kura harness. It reads global skills from `~/.agents/skills/`, which exists because kura's `pi` harness writes it, so removing `pi` from `globalHarnesses` would also take Codex's skills away.
Claude's SessionStart hook runs `kura converge --quiet` when the cwd holds a `kura.json`, so an initialized project is repaired on open.

## Vars

- `BREW_PACKAGES`: formulas, casks, taps and trust entries, as above.
- `HARNESS_DIR`, `HARNESS_ENABLED`, `HARNESS_LINKS`: where the payload is, which harnesses a machine gets, and what each one links.
- `PI_EXTENSIONS`, `AI_SCRIPTS`: the Pi extension manifest and linked scripts.
- `KURA_BIN`: the Homebrew executable path used by the role, even if an old download still shadows it on `PATH`.
- `AGENT_CATALOG`: the catalog's repository URL, the path it is cloned to, and the `commit` CI tests against.
- `AI_DIRS`: the directories the role creates outside any harness home, for kura's config, the linked scripts, the pr-track launch agent, and Cursor's snippets.
- `AI_APP_LINKS`: app configs linked from `files/`, today Cursor's.
- `PR_TRACK`: the poller's launchd label, script path, interval and log file.
- **There is no var for the global artifact set.** `kura sync` derives it from `global: true` in both registries and expands declared dependencies.

## Unmanaged settings

These apps are installed but their settings are not restored, for the reason given.

| App | Why | Manual step |
|---|---|---|
| ChatGPT | Preferences sync with the OpenAI account; the local plist holds only default shortcuts, per-account caches, device ids and window state | Sign in |
| Claude (desktop) | `claude_desktop_config.json` declares no MCP servers and mixes the few UI toggles with account-keyed entries and a local path the app rewrites; the plist holds only window state | Sign in, then set the menu bar and quick-entry options in Settings |

## Notes

The herdr integration is the one thing in `~/.claude/hooks/` this role does not link from the repo: herdr writes `herdr-agent-state.sh` there as a real file and appends its own `SessionStart` entry to `settings.json`, keyed on the absolute hook path. The `herdr` formula comes from the apps role, which runs before this one.

Library and SDK docs come from the Context7 CLI, run on demand via `bunx ctx7` (bun is installed by the apps role) on the free anonymous tier, so nothing is installed and no API key is configured. The usage rule lives in `files/harness/AGENTS.md`; the `CTX7_TELEMETRY_DISABLED` opt-out is exported by the shell role.

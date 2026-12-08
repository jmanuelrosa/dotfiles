# wt

Git worktree workflow helper with optional Herdr workspace integration.

```fish
wt add [-b <branch>] [--no-herdr] [-f/--focus] [-n/--nested] <dir>
wt list
wt remove [--no-herdr] [-f/--force] <name>
wt prune
```

`add` creates a sibling worktree and defaults its branch to the directory name.
It copies root and nested `.env*` files from the main checkout, preserving their relative paths and skipping `.git/`, `node_modules/`, `.venv/`, `venv/`, and `vendor/` directories.
It also merges `.vscode/`, `.claude/`, and `.agents/` into the new checkout, carrying over project-local skills and preserving their symlinks.
It excludes `.claude/worktrees/` from both copies so existing nested worktrees are not duplicated.
It copies `kura.json` from the main checkout when the branch does not track one, so the worktree declares the same skills, agents and bundles.
It grants Pi sandbox access to the repository's shared Git metadata, runs `kura converge --quiet` when `kura.json`, `.claude/` or `.agents/` is present, and installs dependencies from the available lockfile in frozen mode.
`--nested` puts the worktree at `.worktrees/<dir>` inside the main checkout instead, on a branch cut from the fetched origin default branch with no upstream, and records the repo in `${XDG_STATE_HOME:-~/.local/state}/worktrees/repos`, where the `worktree-cleanup` session-start hook finds it and removes the worktree once its branch has landed.
The work bundle's `new-worktree.sh` creates its ticket worktrees through it.
Inside a Herdr session it also opens the worktree as a Herdr workspace labelled with the branch, unless `--no-herdr` is passed; `--focus` changes to the new worktree and focuses that workspace.

`remove` accepts a branch name or path, and inside a Herdr session also closes its workspace unless `--no-herdr` is passed.
`--force` permits Git to remove a dirty worktree, so inspect local changes first.
Run `wt --help` for an overview and `wt <command> --help` (or `wt help <command>`) for a command's options.

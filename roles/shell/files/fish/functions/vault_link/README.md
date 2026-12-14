# vault_link

Moves a project's `.work/` notes into the Obsidian vault at `$OBSIDIAN_VAULT` and leaves a `.work` symlink behind, so agents keep writing where they always did while Obsidian sees one tree.

```fish
vault_link [-n/--dry-run] [-a/--as <folder>] [project]
```

The vault folder mirrors the project's path relative to the vault's parent directory, dropping a leading folder named in `$OBSIDIAN_VAULT_GROUPS`.
With the vault at `~/Developer/brain` and `work` as the group, `~/Developer/work/acme/app` lands in `brain/acme/app` and `~/Developer/side/app` in `brain/side/app`.
`--as` names the folder directly, and is required for a project outside the vault's parent.

A project with no `.work` gets an empty vault folder and the link.
Running it again on a linked project is a no-op, and it refuses when both the project's `.work` and the vault folder already hold notes.
In a Git repo whose ignore rules miss the symlink (a repo can set its own `core.excludesFile`), it appends `.work` to the repo's `info/exclude`.

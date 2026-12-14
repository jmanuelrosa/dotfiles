# Shell exports

`exports.fish` sets the editor, dotfiles checkout location, Obsidian vault location, Colima Docker socket, and AI-tool environment settings.
`OBSIDIAN_VAULT` must match the apps role's `OBSIDIAN_VAULT` and the sandbox write allowance; `OBSIDIAN_VAULT_GROUPS` lists the folders `vault_link` drops from a project path.
These are trusted shell-wide defaults, not project-local environment files.

Edit the snippet to change a default, then open a new shell or run `source ~/.config/fish/conf.d/exports.fish`.
Vault-backed secrets are rendered separately by the shell role.

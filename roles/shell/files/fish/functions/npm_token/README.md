# npm_token

Regular installs and package runners (`npx`, `pnpx`, `bunx`) get no credential from the wrappers.
For a private install, ask for a read-only credential explicitly:

```fish
_npm_token personal npm ci
_npm_token work yarn install --immutable
```

The `auto` selector, used by `yi`, chooses work under `DID_NPM_TOKEN_AS_NPM_TOKEN_UNDER` and personal elsewhere.
Publish and registry administration commands use the same directory rule, with publish credentials instead.
Put the subcommand immediately after the package manager so the wrapper can identify it.

| Registry | Vault | Publish | Private install |
|---|---|---|---|
| npmjs.org | `vars/secrets.yml` | `NPM_TOKEN` | `NPM_READ_TOKEN` |
| Didomi GitLab | `vars/work.yml` | `DID_NPM_TOKEN` | `DID_NPM_READ_TOKEN` |

If you need private installs, add a separate read-only credential for that registry to the vault.
The provisioning role mirrors each credential into its own login keychain item and registers only the item name in Fish.
An empty value removes the item.
If the selected credential is missing or unreadable, the command stops without trying another.
Re-run the relevant role and restart Fish after a change.

The managed `~/.npmrc` reads `PERSONAL_NPM_TOKEN` for npmjs.org and `DID_NPM_TOKEN` for GitLab.
The wrapper sets the project alias `NPM_TOKEN` only for work credentials inside the Didomi directory.
Personal projects that read a token directly should use `PERSONAL_NPM_TOKEN`.
The selected credential reaches the package manager and any child process it starts, not the parent shell.
Keep install scripts disabled unless you trust them.
Direct calls from scripts, IDEs, or git hooks do not use the Fish wrappers.

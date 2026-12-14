set -gx EDITOR code
set -gx DOTFILES_DIR "$HOME/Developer/dotfiles"
set -gx OBSIDIAN_VAULT "$HOME/Developer/brain"
set -gx OBSIDIAN_VAULT_GROUPS work
set -gx DOCKER_HOST "unix://$HOME/.colima/docker.sock"
set -gx GLOW_CONFIG_HOME "$HOME/.config/glow"
set -gx GLOW_STYLE "$GLOW_CONFIG_HOME/solarized-dark.json"

# AI exports
set -gx PI_ASK_USER_DISPLAY_MODE inline
set -gx CTX7_TELEMETRY_DISABLED 1
set -gx HARNESS_POLICY "$DOTFILES_DIR/roles/ai/files/harness/policy/permissions.toml"

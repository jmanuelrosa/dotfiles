# Shortcuts
alias c="clear && printf '\e[3J'"
alias dl='cd ~/Downloads'
alias dt='cd ~/Desktop'

# system
alias rm='rm -i'
alias grep=rg
alias cat=bat
alias less=bat
alias find='fd --hidden --follow --exclude .git --exclude node_modules --no-ignore'

# fish
alias please-clean-history='history clear'

# control
alias please=sudo
alias restart='sudo shutdown -r now'
alias shutdown='sudo shutdown now'

#navigation
alias l='eza --color=auto --icons=auto --long --git --group-directories-first --all --sort=name'
alias lt="eza --tree --level=2 --color=auto --icons=auto --long --all --git --ignore-glob node_modules"

# NPM
alias p=pnpm
# An abbreviation, so the token-bearing _npm_token prefix stays visible before it runs.
abbr --add yi '_npm_token yarn install'

# apps
alias chrome='open -a google\ chrome'

# git
alias g='git'
alias lg='lazygit'

alias brew:update='brew update --force && brew upgrade --greedy --force && brew autoremove && brew cleanup --prune=all --scrub'

# Clean
alias clean:brew='brew autoremove && brew cleanup --prune=all --scrub'
alias clean:docker=clean_docker
alias clean:node=clean_node

alias clean:ai='clean:claude $argv; and clean:pi $argv'
alias clean:ai:skills='clean:claude:skills $argv; and clean:pi:skills $argv'
alias clean:ai:agents='clean:claude:agents $argv; and clean:pi:agents $argv'
alias clean:ai:purge='clean:claude:purge $argv; and clean:pi:purge $argv'

# Remove Claude Code artifacts under a directory tree: skills, agents, whole .claude projects, or everything on the machine
alias clean:claude='clean_claude project'
alias clean:claude:skills='clean_claude skills'
alias clean:claude:agents='clean_claude agents'
alias clean:claude:purge='clean_claude purge'

# Remove Pi artifacts under a directory tree: skills, agents, whole .claude projects, or everything on the machine
alias clean:pi='clean_pi project'
alias clean:pi:skills='clean_pi skills'
alias clean:pi:agents='clean_pi agents'
alias clean:pi:purge='clean_pi purge'

alias clean:system='mo clean; mo optimize'
alias clean:all=clean_all

# docker. The engine is a colima VM, so starting "docker" means starting colima;
# DOCKER_HOST points at that VM's socket in conf.d/exports/exports.fish.
alias docker:start='colima start'
alias docker:stop='colima stop'

# kura. Functions rather than aliases: fish's alias builtin appends $argv to the
# body unconditionally, so an alias holding $argv passes every argument twice.
function kura:skill --wraps kura
    kura $argv --type skill
end

alias pi:debug=pi_debug
alias pi:log=pi_last_error

alias md="glow -w 0"

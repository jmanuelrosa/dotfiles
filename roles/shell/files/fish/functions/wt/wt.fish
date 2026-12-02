function wt --description "Git worktree workflow helper: add, list, remove, prune"
    set -l sub $argv[1]
    set -l rest $argv[2..-1]

    switch $sub
        case add a
            _wt_add $rest
        case list ls l
            git worktree list
        case remove rm r
            _wt_remove $rest
        case prune p
            git worktree prune $rest
        case '' help -h --help
            _wt_help
        case '*'
            _ui err "wt: unknown subcommand '$sub'"
            _wt_help >&2
            return 1
    end
end

function _wt_help
    echo "Usage: wt <subcommand> [args...]"
    echo ""
    echo "Subcommands:"
    echo "  add [-b <branch>] [-h/--herdr] [-f/--focus] [-n/--nested] <dir>"
    echo "                           Create worktree at sibling dir <dir>. Branch defaults"
    echo "                           to <dir>; pass -b/--branch to override (created from"
    echo "                           develop > main > master). Copies root/nested .env* files"
    echo "                           and .vscode/.claude/.agents from the main checkout,"
    echo "                           skipping Git metadata, dependencies, and .claude/worktrees/."
    echo "                           Copies kura.json when the branch does not track one, then"
    echo "                           runs kura converge to install the same skills, agents and"
    echo "                           bundles as the main checkout."
    echo "                           Installs deps from lockfile (frozen) if present."
    echo "                           Pass -h/--herdr to also open the worktree as a workspace"
    echo "                           in the current herdr session. Pass -f/--focus to move to"
    echo "                           the new worktree (cd, and focus the herdr workspace);"
    echo "                           without it the worktree is created in the background."
    echo "                           Writes .pi/sandbox.json so pi's sandbox can write the"
    echo "                           repo's git common dir, which a linked worktree keeps"
    echo "                           outside its own directory."
    echo "                           Pass -n/--nested to create it at .worktrees/<dir> inside"
    echo "                           the main checkout instead, from the fetched origin default"
    echo "                           branch with no upstream, and register the repo for the"
    echo "                           worktree-cleanup hook."
    echo "  list                     List all worktrees"
    echo "  remove [-h/--herdr] [-f/--force] <name>"
    echo "                           Remove a worktree (by branch name or path). Pass -h/--herdr"
    echo "                           to also close its workspace in the current herdr session."
    echo "  prune                    Prune stale worktree metadata"
end

function _wt_in_herdr
    set -q HERDR_ENV; and type -q herdr
end

function _wt_pi_sandbox --argument-names target
    # A linked worktree keeps its gitdir under the main checkout's `.git`, which is a
    # sibling of the worktree rather than a child. pi-sandbox grants `allowWrite: ["."]`,
    # so every git write in here (index.lock, refs, objects) lands outside the grant and
    # fails with `Operation not permitted`. Claude Code never sees it, because its
    # `sandbox.excludedCommands` runs git unsandboxed; pi-sandbox has no per-command
    # exclusion, so the grant has to name the path instead. Project entries are unioned
    # with the global ones and non-glob entries are prefix-matched, so one entry covers
    # the whole common dir.
    set -l common (git -C $target rev-parse --git-common-dir 2>/dev/null)
    if test -z "$common"
        return 0
    end
    if not string match -q '/*' -- $common
        set common $target/$common
    end
    set common (realpath $common 2>/dev/null)

    set -l inside (realpath $target 2>/dev/null)
    if test -z "$common"; or test -z "$inside"; or string match -q "$inside/*" -- $common
        return 0
    end

    _ui step "Granting pi's sandbox write access to "(_ui path $common)
    mkdir -p $target/.pi
    printf '{\n  "filesystem": {\n    "allowWrite": ["%s"]\n  }\n}\n' $common >$target/.pi/sandbox.json
    # The file names itself, because a `.gitignore` is not covered by its own patterns and
    # `git status` would report `.pi/` as untracked for that one file. Same containment
    # kura gives `.agents/`, and for the same reason: a project's root `.gitignore`
    # is not ours to edit.
    printf '%s\n' .gitignore sandbox.json >$target/.pi/.gitignore
end

function _wt_register --argument-names main_wt
    # The worktree-cleanup hook reads this list to find the repos that hold nested worktrees.
    # The work bundle's new-worktree.sh writes the same file.
    set -l state ~/.local/state
    if set -q XDG_STATE_HOME; and test -n "$XDG_STATE_HOME"
        set state $XDG_STATE_HOME
    end
    set -l registry $state/worktrees/repos
    mkdir -p (path dirname $registry)
    if not command grep -qxF -- $main_wt $registry 2>/dev/null
        echo $main_wt >>$registry
    end
end

function _wt_herdr_workspace_id --argument-names abs_path
    herdr worktree list --json 2>/dev/null \
        | jq -r --arg p $abs_path \
        '[.. | objects | select(.path? == $p) | .open_workspace_id] | map(select(. != null)) | first // empty'
end

function _wt_add
    argparse 'b/branch=' h/herdr f/focus n/nested -- $argv
    or return 1

    set -l dir $argv[1]
    if test -z "$dir"
        _ui err "wt add: missing directory name"
        echo "Usage: wt add [-b <branch>] [-h/--herdr] [-f/--focus] [-n/--nested] <dir>" >&2
        return 1
    end

    if not git rev-parse --git-dir >/dev/null 2>&1
        _ui err "wt: not inside a git repository"
        return 1
    end

    set -l branch $_flag_branch
    if test -z "$branch"
        set branch $dir
    end

    set -l main_wt (git worktree list --porcelain | head -n 1 | string replace 'worktree ' '')
    set -l target (path dirname $main_wt)/$dir
    if set -q _flag_nested
        if string match -q -- '*/*' $dir; or string match -q -- '.*' $dir
            _ui err "wt add: --nested takes a name, not a path: $dir"
            return 1
        end
        set target $main_wt/.worktrees/$dir
        # A repo can set its own core.excludesFile, so the global ignore is not enough.
        if not git -C $main_wt check-ignore -q .worktrees/$dir
            set -l common (git -C $main_wt rev-parse --path-format=absolute --git-common-dir)
            mkdir -p $common/info
            echo .worktrees/ >>$common/info/exclude
        end
    end

    if test -e $target
        _ui err "wt add: target already exists: "(_ui path $target)
        return 1
    end

    set -l base (git -C $main_wt symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | string replace -r '^origin/' '')
    if test -z "$base"
        for candidate in develop main master
            if git -C $main_wt show-ref --verify --quiet refs/heads/$candidate
                set base $candidate
                break
            end
        end
    end
    if test -z "$base"
        set base HEAD
    end

    # A nested worktree is a ticket's build tree, so it starts from what origin has now,
    # and with no upstream: tracking origin/<default> would aim a bare push at it.
    set -l track_args
    if set -q _flag_nested; and test "$base" != HEAD
        if git -C $main_wt fetch --quiet origin; and git -C $main_wt show-ref --verify --quiet refs/remotes/origin/$base
            set base origin/$base
            set track_args --no-track
        end
    end

    if git show-ref --verify --quiet refs/heads/$branch
        _ui step "Checking out existing branch '$branch' into $dir/"
        git worktree add $target $branch; or return 1
    else if git show-ref --verify --quiet refs/remotes/origin/$branch
        _ui step "Creating local branch '$branch' tracking origin/$branch into $dir/"
        git worktree add -b $branch $target origin/$branch; or return 1
    else
        _ui step "Creating new branch '$branch' from '$base' into $dir/"
        git worktree add $track_args -b $branch $target $base; or return 1
    end

    for envfile in (command find $main_wt -type d \( -name .git -o -name node_modules -o -name .venv -o -name venv -o -name vendor -o -path '*/.claude/worktrees' -o -path '*/.worktrees' \) -prune -o \( -type f -o -type l \) -name '.env*' -print0 | string split0)
        set -l relative (string replace -- "$main_wt/" "" $envfile | string collect)
        set -l destination $target/$relative
        _ui step "Copying $relative"
        mkdir -p (path dirname $destination | string collect); or return 1
        cp $envfile $destination; or return 1
    end

    for config_dir in .vscode .claude .agents
        if test -d $main_wt/$config_dir
            _ui step "Copying $config_dir/"
            mkdir -p $target/$config_dir; or return 1
            for config_path in (command find -H $main_wt/$config_dir -mindepth 1 -maxdepth 1 -print0 | string split0)
                if test "$config_path" = "$main_wt/.claude/worktrees"
                    continue
                end
                cp -R $config_path $target/$config_dir/; or return 1
            end
        end
    end

    if test -f $main_wt/kura.json; and not test -e $target/kura.json
        _ui step "Copying kura.json"
        cp $main_wt/kura.json $target/kura.json; or return 1
    end

    _wt_pi_sandbox $target

    if set -q _flag_nested
        _wt_register $main_wt
    end

    set -l prev_dir $PWD
    cd $target

    if test -f kura.json; or test -d .claude; or test -d .agents
        kura converge --quiet
    end

    if test -f pnpm-lock.yaml
        _ui step "pnpm install --frozen-lockfile"
        pnpm install --frozen-lockfile
    else if test -f bun.lock; or test -f bun.lockb
        _ui step "bun install --frozen-lockfile"
        bun install --frozen-lockfile
    else if test -f package-lock.json
        _ui step "npm ci"
        npm ci
    else if test -f yarn.lock
        _ui step "yarn install --frozen-lockfile"
        yarn install --frozen-lockfile
    end

    set -l focus_arg --no-focus
    if set -q _flag_focus
        set focus_arg --focus
    end

    if set -q _flag_herdr
        if _wt_in_herdr
            _ui step "Opening worktree in herdr"
            if not herdr worktree open --path $target --label $branch $focus_arg
                _ui err "wt: herdr worktree open failed (the worktree was created regardless)"
            end
        else
            _ui warn "wt: --herdr ignored (not inside a herdr session)"
        end
    end

    _ui done "Worktree '$branch' ready at "(_ui path $target)

    if not set -q _flag_focus
        cd $prev_dir
    end
end

function _wt_remove
    argparse f/force h/herdr -- $argv
    or return 1

    set -l target $argv[1]
    if test -z "$target"
        _ui err "wt remove: missing worktree name or path"
        return 1
    end

    set -l force_args
    if set -q _flag_force
        set force_args --force
    end

    set -l resolved
    if test -d $target
        set resolved (path resolve $target)
    else
        set -l current ""
        for line in (git worktree list --porcelain)
            if string match -q 'worktree *' -- $line
                set current (string replace 'worktree ' '' -- $line)
            else if string match -q "branch refs/heads/$target" -- $line
                set resolved $current
                break
            end
        end
    end

    set -l remove_arg $target
    if test -n "$resolved"
        set remove_arg $resolved
    end

    set -l ws_id
    if set -q _flag_herdr
        if _wt_in_herdr
            if test -n "$resolved"
                set ws_id (_wt_herdr_workspace_id $resolved)
            end
        else
            _ui warn "wt: --herdr ignored (not inside a herdr session)"
        end
    end

    git worktree remove $force_args $remove_arg
    or return $status

    if test -n "$ws_id"
        _ui step "Closing herdr workspace $ws_id"
        if not herdr workspace close $ws_id
            _ui err "wt: herdr workspace close failed (the worktree was removed regardless)"
        end
    end

    _ui done "Removed worktree "(_ui path $remove_arg)
end

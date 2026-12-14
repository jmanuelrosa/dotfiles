function vault_link --description "Move a project's .work notes into the Obsidian vault and link them back"
    argparse -n vault_link h/help n/dry-run 'a/as=' -- $argv
    or return 2

    if set -q _flag_help
        echo "Usage: vault_link [-n/--dry-run] [-a/--as <folder>] [project]"
        echo ""
        echo "Moves <project>/.work into \$OBSIDIAN_VAULT and leaves a .work symlink in its place."
        echo ""
        echo "  project        Directory that holds .work (default: the current directory)"
        echo "  -a/--as        Vault folder to use instead of the one derived from the project path"
        echo "  -n/--dry-run   Print the plan without changing anything"
        return 0
    end

    if test -z "$OBSIDIAN_VAULT"
        _ui err "vault_link: OBSIDIAN_VAULT is not set"
        return 1
    end

    set -l vault (path resolve -- $OBSIDIAN_VAULT)
    set -l project $PWD
    set -q argv[1]; and set project $argv[1]
    set project (path resolve -- $project)

    if test "$project" = "$vault"; or string match -q -- "$vault/*" $project
        _ui err "vault_link: "(_ui path $project)" is inside the vault"
        return 1
    end

    set -l folder $_flag_as
    if test -z "$folder"
        # The vault mirrors the tree it sits in, minus grouping folders such as work/,
        # so each company lands at the vault root.
        set -l root (path dirname -- $vault)
        if not string match -q -- "$root/*" $project
            _ui err "vault_link: "(_ui path $project)" is outside "(_ui path $root)", pass --as <folder>"
            return 1
        end
        set -l segments (string split / -- (string replace -- "$root/" '' $project))
        if set -q segments[2]; and contains -- $segments[1] $OBSIDIAN_VAULT_GROUPS
            set -e segments[1]
        end
        set folder (string join / -- $segments)
    end
    set folder (string trim -c / -- $folder)

    set -l target $vault/$folder
    set -l link $project/.work

    if test -L $link
        if test (path resolve -- $link) = (path resolve -- $target)
            _ui ok "Already linked: "(_ui path $link)" -> "(_ui path $target)
            return 0
        end
        _ui err "vault_link: "(_ui path $link)" already points to "(_ui path (readlink $link))
        return 1
    end

    if test -e $link; and not test -d $link
        _ui err "vault_link: "(_ui path $link)" is not a directory"
        return 1
    end

    set -l target_has_notes 0
    test -d $target; and test (count (command ls -A $target)) -gt 0; and set target_has_notes 1
    if test -d $link; and test $target_has_notes -eq 1
        _ui err "vault_link: both "(_ui path $link)" and "(_ui path $target)" hold notes, merge them by hand first"
        return 1
    end

    if set -q _flag_dry_run
        if test -d $link
            _ui note "Would move "(_ui path $link)" to "(_ui path $target)
        else
            _ui note "Would create "(_ui path $target)
        end
        _ui note "Would link "(_ui path $link)" -> "(_ui path $target)
        return 0
    end

    command mkdir -p (path dirname -- $target)
    or return 1
    if test -d $link
        test -d $target; and command rmdir $target
        command mv $link $target
        or return 1
        _ui step "Moved "(_ui path $link)" to "(_ui path $target)
    else
        command mkdir -p $target
        or return 1
    end
    command ln -s $target $link
    or return 1

    # A repo can set its own core.excludesFile, so the global ignore is not enough.
    if git -C $project rev-parse --git-dir >/dev/null 2>&1
        and not git -C $project check-ignore -q .work
        set -l common (git -C $project rev-parse --path-format=absolute --git-common-dir)
        command mkdir -p $common/info
        echo .work >>$common/info/exclude
        _ui note "Excluded .work in "(_ui path $common/info/exclude)
    end

    _ui done "Linked "(_ui path $link)" -> "(_ui path $target)
end

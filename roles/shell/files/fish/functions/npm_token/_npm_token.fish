function _npm_token --description "Run a package manager with one registry credential from the login keychain"
    set -l mode $argv[1]
    set -e argv[1]

    set -l directory_scope personal
    if set -q NPM_TOKEN_WORK_DIRECTORY
        if test "$PWD" = "$NPM_TOKEN_WORK_DIRECTORY"; or string match -q -- "$NPM_TOKEN_WORK_DIRECTORY/*" "$PWD"
            set directory_scope work
        end
    end

    set -fx PERSONAL_NPM_TOKEN ""
    set -fx DID_NPM_TOKEN ""
    set -fx NPM_TOKEN ""

    set -l key
    switch "$mode"
        case --publish-only
            if contains -- "$argv[1]" npm pnpm bun yarn; and contains -- "$argv[2]" publish unpublish deprecate dist-tag owner access team token whoami
                if test "$directory_scope" = work
                    set key DID_NPM_TOKEN
                else
                    set key NPM_TOKEN
                end
            end
        case personal work auto
            if not contains -- "$argv[1]" npm pnpm bun yarn; or not contains -- "$argv[2]" install i ci add
                _ui warn 'Use _npm_token personal|work|auto <npm|pnpm|bun|yarn> <install|i|ci|add> ...' >&2
                return 1
            end
            if test "$mode" = auto
                set mode $directory_scope
            end
            if test "$mode" = work
                set key DID_NPM_READ_TOKEN
            else
                set key NPM_READ_TOKEN
            end
        case '*'
            _ui warn 'Choose personal, work or auto for a private install.' >&2
            return 1
    end

    if set -q key[1]
        set -l token
        for item in $NPM_TOKEN_KEYCHAIN_ITEMS
            set -l fields (string split -m 2 : -- $item)
            if test "$fields[1]" = "$key"
                set token (security find-generic-password -s $fields[2] -a $fields[3] -w 2>/dev/null); or set token
                break
            end
        end
        if test -z "$token"
            _ui warn "No $key in the login keychain; not running $argv[1]." >&2
            return 1
        end

        switch $key
            case 'DID_*'
                set -fx DID_NPM_TOKEN $token
                if test "$directory_scope" = work
                    set -fx NPM_TOKEN $token
                end
            case '*'
                set -fx PERSONAL_NPM_TOKEN $token
        end
    end

    # yarn v1 aborts on any unset ${VAR} in .npmrc, where npm and yarn 2+ tolerate it.
    if test "$argv[1]" = yarn
        for variable in PERSONAL_NPM_TOKEN DID_NPM_TOKEN NPM_TOKEN
            set -q $variable; or set -fx $variable ""
        end
    end

    command $argv
end

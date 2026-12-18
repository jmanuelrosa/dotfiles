# Television shell pickers

`tv_change_dir` opens the `dirs` cable, changes to the selected directory, and repaints the command line.
History search on Ctrl-R is Atuin's, configured in [atuin/config.toml](../../../atuin/config.toml).

The managed cables show their main shortcuts above the search input and label previews with the selected entry.
Panels share the Solarized theme, horizontal padding, and wrapped previews.
Jira's named sources show the active view while cycling with `Ctrl-S`.

These functions run in an interactive prompt and require `tv`.
`config.fish` binds `tv_change_dir` to `alt-c`.

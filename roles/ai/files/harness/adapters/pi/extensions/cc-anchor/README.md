# cc-anchor

Keep the current goal and next step visible above Pi's prompt when switching between sessions.

- `/anchor <goal>` sets the goal. Bare `/anchor` shows it.
- `/next <step>` sets the next step. Bare `/next` clears it.
- `/board` shows open Pi and Claude sessions, with sessions needing attention first. Reopen it to refresh the list.

Notes follow the active conversation branch and stay out of model requests.
Pi saves them with the session once it contains a conversation message; closing a new session before chatting leaves no session file.
Unlike the Claude mod, the Pi extension does not infer a goal or send reminders.

Both adapters publish live rows through `roles/ai/files/harness/hooks/anchor-board.sh` to a private per-user cache under `XDG_CACHE_HOME` (or `~/.cache`).
The board does not read other conversations. It hides expired rows and removes a row on normal exit.
Pi only publishes from the terminal UI and does not publish sessions started with `--no-session`.

`lib/python/tests/test_pi_cc_anchor.py` covers the commands, widget, restoration from history, and shared board.

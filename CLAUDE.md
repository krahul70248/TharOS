# TharOS Bot: notes for Claude

A Telegram ⇄ Claude Code bridge for the owner's home PC (Windows 11, Python 3.12, stdlib only). Read `README.md` and `docs/ARCHITECTURE.md` first.

- **Never print or commit `.env`.** It holds the bot token and owner id. `state/`, `logs/` and `inbox/` are git-ignored runtime data.
- After changing code, run `python -m py_compile tharos/*.py *.py hooks/*.py`, then send `/restart` from Telegram (or Restart in the tray menu). After changing the tray/settings code, Quit the tray and open TharOS from the Start menu.
- The bot must stay the **only** `getUpdates` poller for this token. Live sessions use the file relay in `tharos/live.py`.
- Keep `hooks/claude_hook.py` fast and non-blocking. It runs on every Claude Code turn on this PC. The one exception is `PreToolUse` on AskUserQuestion for the `/takeit` session, which waits for the Telegram poll answer.
- Log every user-visible change in `docs/CHANGELOG.md`.

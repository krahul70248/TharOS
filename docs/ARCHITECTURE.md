# TharOS architecture

```
 📱 Telegram (owner only)
        │  long-poll getUpdates (single poller per token)
        ▼
 ┌──────────────────────────── tharos_bot.py ─────────────────────────────┐
 │ supervisor (restarts on crash, /restart = exit 3, /shutdown = exit 10)  │
 │   └─ bot process (single instance: lock on 127.0.0.1:47631)             │
 │        ├─ auth gate: from.id == OWNER_CHAT_ID and private chat          │
 │        ├─ commands (/status /cd /sh /screenshot /live …)                │
 │        ├─ route "claude" ─► job queue ─► worker thread                  │
 │        │                     └─ claude -p --output-format stream-json   │
 │        │                        --resume <sid> --permission-mode <mode> │
 │        │                        (env THAROS_JOB=1, cwd = /cd folder)    │
 │        │                        → progress message edited every 4 s     │
 │        │                        → final reply (Markdown → TG HTML)      │
 │        ├─ route "live:<name>" ─► state/live/<name>.inbox.jsonl          │
 │        └─ route "take" ─► console_input helper ─► typed into the       │
 │             terminal (AttachConsole + WriteConsoleInputW)               │
 │             TakeOver thread tails its transcript ─► progress + replies  │
 └─────────────────────────────────────────────────────────────────────────┘
                                         │ tail (cursor file)
                                         ▼
          live Claude terminal: Monitor runs `tharos_live.py watch <name>`
          → each line = event in that session → replies via tharos_notify.py

 Any Claude Code session ── hooks (SessionStart, UserPromptSubmit, Notification, Stop, SessionEnd)
     ─► hooks/claude_hook.py
     └─ records PID/cwd/transcript/last Notification in state/claude_sessions/<id>.json (/live, /takeit)
     └─ skips THAROS_JOB=1 jobs, respects /notify, Stop only if turn ≥ 60 s
     └─ spawns detached `pythonw tharos_notify.py` (never blocks Claude)
```

## Desktop side

```
 tharos_tray.pyw (tray icon, ~13 MB) ──┐                ┌── tharos_settings.pyw (tkinter, only while open)
                                       └─ tharos/app.py ┘
          status / stop / restart over 127.0.0.1 (tharos/control.py)
              ├─ :47630 supervisor  (stop: forwards to the bot, kills it after 10 s if it doesn't exit)
              └─ :47631 bot         (status JSON; stop/restart = exit 10/3, forced after 4 s)
 Installed per user by setup.cmd → scripts/install.ps1: Start menu shortcut, HKCU Run "TharOS"
 (tray --autostart), HKCU Uninstall\TharOS (Apps & Features), Claude Code hooks.
```

## Key decisions

- **Headless `claude -p` per message, resumed by session id.** Works with no terminal open, survives reboots, and each job is killable (`taskkill /T`). The session id is fixed up front (`--session-id`) so `/sessions` and `/resume` can address it.
- **Short sessions, continuity from the history.** Resuming makes Claude re-read the whole session before its first step, so one ever-growing session got slow: at 376K tokens a "Hi" took 38 s on a cold cache, while a fresh `claude -p` answers in about 2 s. A fresh session starts once the last one passes `SESSION_MAX_TOKENS` (80K) or sat idle `SESSION_IDLE_MIN` (2 h). Nothing is lost: each prompt's `[TharOS context]` block carries the recent chat and the matching history. A session picked with `/resume` is kept as it is.
- **PC control is an MCP server, not scripts.** Each job loads `tharos_pc.py` (`--mcp-config state/mcp.json`, `alwaysLoad` so its tools skip tool search, `--allowedTools mcp__tharos__*` so they skip the permission classifier). The server lives for the job, so a step is an in-process call (milliseconds) instead of a new PowerShell with `Add-Type` (5-8 s each before). Windows are read with UI Automation: one cached `FindAllBuildCache` call per window (0.05-0.5 s) gives numbered controls that Claude clicks and types into by number. It is exact and cheaper than reading a screenshot, as in Windows-MCP and Microsoft's UFO2. Chromium/Electron apps build their tree only once asked and only for visible pages, so snapshots focus the window and ask again once. Screenshots (mss + Pillow, ~0.2 s) are for checking visuals. Input is `SendInput` (Unicode for any language); focus uses the last-input rule (a no-op input first), then `AttachThreadInput`. Keys and text go only to the window being worked on: if another app came in front, it is refocused first.
- **Memory is separate from history.** History answers "what did we say"; `state/memory.json` holds short facts that should simply be known, and every request starts with them. Claude adds them when asked ("remember …") or when a fact is clearly lasting, and says so; secrets are refused. `/memory` shows and deletes them.
- **Reminders and tasks run in the bot.** `state/schedule.json` (one locked file); the bot checks every 15 s. A reminder is a message with snooze buttons, a task is a TharOS job with a scheduled kind. Repeating items missed while the PC was off fire once, marked late, then move to their next time.
- **One HTTPS connection per thread to Telegram**, reused (keep-alive): about 0.2 s per call instead of 0.7 s with a new TLS handshake each time. A request is resent at once only when a reused connection was found closed, never after a timeout (it may have arrived).
- **Prompt goes over stdin.** This avoids Windows command-line quoting and length limits.
- **The daemon is the single Telegram poller.** Live sessions get messages through a file relay rather than polling Telegram themselves, because two pollers on one token return `409 Conflict`. The same applies to the official `telegram@claude-plugins-official` channel plugin: don't run it on this token while TharOS runs. Create a second bot if you want both.
- **`/takeit` types into the real terminal instead of resuming the session headlessly.** A second `claude --resume` on a session that is open at the desk forks it, and the desk view never sees the new turns. Typing keeps one session, one context, and the desk in sync. The text is written in one burst, which Claude Code treats as a paste, so newlines stay newlines and only the final Enter submits.
- **Replies come from the transcript, not the screen.** The transcript `.jsonl` has every prompt, tool call and reply, plus a `turn_duration` entry when a turn ends. Permission prompts are only visible through the `Notification` hook, which is why the hook writes a registry.
- **Every message has a recorded source** (`state/ledger.jsonl`, `tharos/ledger.py`). Several processes append to it (the bot, `tharos_notify.py` from sessions and the hook), one short line per write. A reply is understood by looking the replied-to message id up there; a session's own sends are identified by walking up to its `claude.exe` and reading the hook registry.
- **Routing is explicit.** While a session is controlled, plain messages are typed into it and only `/thar` reaches TharOS. The earlier model-based router (1.3.0) guessed wrong at times, so it was removed. Each typed message ends with `TAKE_BRIEF`, so sessions that never got the SessionStart brief still send screenshots and files through `tharos_notify.py`.
- **History is kept forever and searched, not stuffed into the prompt** (`tharos/history.py`). The ledger is the append-only write log; an incremental FTS5 index (Porter stemming, BM25 with a mild recency boost) sits beside it, and big ledgers are moved to archives rather than trimmed. A TharOS job gets the recent chat plus the top keyword matches with their neighbours, capped at about 7,000 characters, and then searches more itself with `tharos_history.py`. This is how Claude Code works too: agentic keyword search, no embeddings. It costs milliseconds and no model. Embeddings could be added later as a re-ranker if keyword recall falls short.
- **The standard library only.** No pip installs are needed. `psutil` is optional. Pillow is used only by `scripts/make_icons.py` to redraw the logo; the `.ico`/`.png` files are committed.
- **The tray is a controller, not a host.** It talks Win32 directly (`Shell_NotifyIconW` through ctypes) and only polls the control ports, so it costs little and closing it never stops the bot. The control channel reuses the single-instance lock sockets, so no new port or file is needed and only localhost can reach it.
- **Questions are polls, answered through a hook.** Claude Code's AskUserQuestion can be answered by a `PreToolUse` hook that returns `updatedInput` with `answers` (tested: the session receives them as if picked in the terminal, and no picker is shown). The hook does that only for the `/takeit` session, so desk sessions are unaffected. Headless `claude -p` has no AskUserQuestion, so jobs call `tharos_ask.py`. Both use `tharos/asks.py`: the asker sends the poll itself (sending is fine; only `getUpdates` is exclusive) and waits on `state/asks/<poll_id>.json`, which the bot fills from `poll_answer` updates. This is the one place the hook blocks (matcher-limited, 3600 s timeout).
- **Named launchers instead of a frozen build.** Task Manager names processes by the exe's File description, so `scripts/make_exe.py` copies `pythonw.exe` into Python's folder (it needs `python3xx.dll` and the stdlib beside it) and rewrites its version and icon resources (`UpdateResourceW`), with the signature table removed. That costs about 100 KB and nothing at runtime, unlike bundling Python with PyInstaller.
- **Installed in place, per user.** TharOS runs from its folder (the hooks, the session brief and the code all point there), so the installer only registers it with Windows. No admin rights are needed, and a re-run repairs it. Uninstall leaves the folder and its data.
- **Permission mode `auto` by default.** Claude's classifier approves routine actions. `/mode bypassPermissions` turns on full remote control when you need it.

## State files (`state/`, git-ignored)

| File | Purpose |
|---|---|
| `state.json` | offset, cwd, current session, mode/model/effort, notify, route (`claude`, `live:<name>`, `take`), `take` target, history |
| `live/<name>.json` | live session meta + heartbeat (`last_seen`, online if < 90 s) |
| `live/<name>.inbox.jsonl` / `.cursor` | relayed messages and the watcher's read position |
| `ledger.jsonl` | every chat message (both ways) with its source and routing (`tharos/ledger.py`); append-only, moved to `history/` past 2 MB |
| `history.db`, `history/ledger-*.jsonl` | FTS5 search index of the whole chat, and archived ledgers (never deleted) (`tharos/history.py`) |
| `claude_sessions/<session-id>.json` | written by the hook: claude.exe PID, cwd, transcript, last event, pending Notification. Pruned 3 days after the process exits |
| `mcp.json` | MCP config for jobs (written at each job start) |
| `memory.json`, `schedule.json` (+ `.lock`) | long-term memory; reminders and scheduled tasks |
| `health.json`, `usage.jsonl` | heartbeat, boot time and alert throttling; one line per finished job |
| `clipboard/`, `start_apps.json` | clipboard images/text sent to you (pruned daily); the Start menu app list (cached a day) |
| `screenshot.jpg`, `camera.jpg`, `last_*.txt/md` | temp outputs |

Uploaded files go to `inbox/YYYY-MM-DD/`. Logs go to `logs/tharos.log` and `logs/supervisor.log` (rotating, 1 MB × 5).

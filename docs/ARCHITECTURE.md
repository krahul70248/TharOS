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

## Key decisions

- **Headless `claude -p` per message, resumed by session id.** Works with no terminal open, survives reboots, and each job is killable (`taskkill /T`). The session id is fixed up front (`--session-id`) so `/sessions` and `/resume` can address it.
- **Prompt goes over stdin.** This avoids Windows command-line quoting and length limits.
- **The daemon is the single Telegram poller.** Live sessions get messages through a file relay rather than polling Telegram themselves, because two pollers on one token return `409 Conflict`. The same applies to the official `telegram@claude-plugins-official` channel plugin: don't run it on this token while TharOS runs. Create a second bot if you want both.
- **`/takeit` types into the real terminal instead of resuming the session headlessly.** A second `claude --resume` on a session that is open at the desk forks it, and the desk view never sees the new turns. Typing keeps one session, one context, and the desk in sync. The text is written in one burst, which Claude Code treats as a paste, so newlines stay newlines and only the final Enter submits.
- **Replies come from the transcript, not the screen.** The transcript `.jsonl` has every prompt, tool call and reply, plus a `turn_duration` entry when a turn ends. Permission prompts are only visible through the `Notification` hook, which is why the hook writes a registry.
- **The standard library only.** No pip installs are needed. `psutil` is optional.
- **Permission mode `auto` by default.** Claude's classifier approves routine actions. `/mode bypassPermissions` turns on full remote control when you need it.

## State files (`state/`, git-ignored)

| File | Purpose |
|---|---|
| `state.json` | offset, cwd, current session, mode/model/effort, notify, route (`claude`, `live:<name>`, `take`), `take` target, history |
| `live/<name>.json` | live session meta + heartbeat (`last_seen`, online if < 90 s) |
| `live/<name>.inbox.jsonl` / `.cursor` | relayed messages and the watcher's read position |
| `claude_sessions/<session-id>.json` | written by the hook: claude.exe PID, cwd, transcript, last event, pending Notification. Pruned 3 days after the process exits |
| `screenshot.jpg`, `camera.jpg`, `last_*.txt/md` | temp outputs |

Uploaded files go to `inbox/YYYY-MM-DD/`. Logs go to `logs/tharos.log` and `logs/supervisor.log` (rotating, 1 MB × 5).

# Operating TharOS

## Start, stop and autostart
| Action | Command |
|---|---|
| Start (hidden) | `powershell -File D:\Projects\TharOS_Bot\scripts\start.ps1` |
| Stop | `powershell -File D:\Projects\TharOS_Bot\scripts\stop.ps1` |
| Status + last log lines | `powershell -File D:\Projects\TharOS_Bot\scripts\status.ps1` |
| Start at Windows login | `scripts\install_autostart.ps1` (Startup-folder shortcut, no admin) |
| Remove autostart | `scripts\uninstall_autostart.ps1` |
| Restart after code edits | send `/restart` in Telegram |

## Keeping the PC reachable while you're out
- With `KEEP_AWAKE=1` (the default), TharOS blocks system sleep while it runs. The screen can still turn off.
- **Autostart needs a logged-in Windows session.** After a power cut or Windows Update reboot, TharOS starts only once someone logs in. Options:
  - Enable BIOS "Restore on AC power loss", plus Windows auto sign-in (`netplwiz`), to come back unattended.
  - Or rely on `/status` and the 🟢 "TharOS online" message to know when it's back.
- `/screenshot` needs an unlocked desktop session. A locked screen gives a black image.
- `/camera` uses ffmpeg (DirectShow), which must be on `PATH`. It defaults to the first non-virtual camera; `/camera list` shows the others. It waits 1.5 s for auto-exposure, so a capture takes ~4 s, and the webcam light turns on while it runs. If another app (Teams, Zoom, OBS) holds the camera, the capture fails with the ffmpeg error. Very dark photos get a "lights off or camera covered?" note.

## Desktop app (tray, settings, install)
- Install, repair or update: double-click `setup.cmd`. Uninstall: Settings > Apps > TharOS, or `scripts\uninstall.ps1`. The folder and its data stay.
- Tray right-click: Start / Stop / Restart. Stop is clean: the bot says "stopped from the PC" and exits; if it hangs, the supervisor kills it after 10 s.
- "Running (restart to finish updating)" in the tray means a TharOS started before 1.6.0 is running: it works, but the tray can only stop it by force. Restart it once.
- Settings are saved to `.env` (comments kept); a running TharOS needs a restart to use them (the window offers one).
- Task Manager lists TharOS as **TharOS** (tray, settings) and **TharOS Bot** (supervisor, bot). Those are launchers in Python's folder built by `scripts/make_exe.py`. After updating Python, run `setup.cmd` again to rebuild them; until then TharOS falls back to `pythonw.exe` and shows as Python.
- Redraw the logo: `python scripts\make_icons.py` (needs Pillow; only at design time).

## Controlling running Claude terminals (`/live`, `/takeit`)
- Sessions appear in `/live` as soon as Claude Code starts (SessionStart hook). Sessions opened before the hooks were installed are found by a process scan and matched to the newest transcript in their folder; they get an exact match after their next turn.
- Only real terminals can be taken over (VS Code terminal, Windows Terminal, cmd, PowerShell). The VS Code Claude *chat panel* and headless `claude -p` runs are not listed.
- Typing at the desk and from the phone at the same time mixes the keystrokes. While a permission prompt is open, TharOS refuses plain messages (they would press the prompt's keys): answer with `/key 1`, `/key 2` or `/key esc`.
- Output of Claude's own slash commands (`/context`, `/cost`…) is shown only in the terminal, not the transcript: use `/screenshot` to see it.
- Hook changes in `~/.claude/settings.json` take effect for sessions started afterwards; already-open sessions keep the hook list they started with (they still register on their next `Stop`).

## Replies and routing
- Reply to any message (TharOS's, a session's or your own) to ask about it: TharOS knows which session or project sent it and can open that session's transcript.
- While controlling a session with `/takeit`, every message is typed into that session. Nothing is guessed. `/thar <msg>` (or a voice note that starts with "TharOS…") goes to TharOS instead. Messages typed into the session end with a short TharOS note, so it sends screenshots and files to Telegram (`tharos_notify.py`) instead of making an artifact or giving a link.
- When no session is controlled, plain messages go to TharOS as before (`/thar` works too).

## Questions (polls)
- A question from the session you control, or from a TharOS job, arrives as a poll with a short intro. Tap an option, or type your answer (or pick "✍️ Other"). The poll then closes and shows your choice.
- Nobody answers within 55 min (session) or the job's timeout (`tharos_ask.py --timeout`, default 50 min): the poll is closed and Claude is told you didn't answer.
- Open questions are files in `state/asks/` (pruned after 7 days). From any script: `python tharos_ask.py "Question?" -o A -o B [--multi]`.
- If a question shows in the terminal instead, the session isn't the one under `/takeit`, or it was started before the `PreToolUse` hook was installed (hooks load when a session starts).

## Conversation history
- Every message, both ways, is appended to `state/ledger.jsonl` and indexed into `state/history.db` (SQLite FTS5, BM25), incrementally on each TharOS request and every 10 minutes. Over 2 MB the ledger moves to `state/history/ledger-<time>.jsonl`. Nothing is deleted.
- Before a TharOS job runs, its prompt gets a `[TharOS context]` block: the controlled session, the replied-to message, the last 12 messages, and the earlier messages that best match the request (with their neighbours), about 2K tokens at most. The job can search further itself.
- From a terminal: `python tharos_history.py search "<words>" [--project X] [--days N]` · `show <id> --around 5` · `recent 30` · `stats`.

## Every Claude session is part of TharOS
- At start (and after resume or compaction) each Claude Code session gets the TharOS brief from the hook: ask for a screenshot, a file or "send it" and it arrives in your Telegram chat, tagged with the project.
- From any terminal: `python tharos_notify.py --tag <project> --file <path>` · `--screenshot` for the whole screen · plain text as arguments.
- Voice notes you send land in `inbox/<date>/voice_*.ogg`; `python tharos_transcribe.py <file>` turns one into text offline.
- `THAROS_SESSION_BRIEF=0` in `.env` turns the brief off. Sessions already open get it at their next start or compaction.

## Voice notes
- A voice note (or round video) with no text is transcribed by `tharos_transcribe.py` (faster-whisper on the CPU, cached `medium.en` model, nothing leaves the PC) and then routed like a typed message. A caption is kept and the transcript is added after it. You get the transcript back (🎤) so you can see what was heard.
- Speed: about 8 s for a short note (model load ~4 s plus ~1x real time). Transcription runs on its own thread, so commands keep working meanwhile. Notes are handled in the order sent.
- `medium.en` is English-only. If transcription fails, the file is kept and attached to your next message, as before. Audio files (music, recordings sent as files) are not transcribed automatically.

## Settings (`.env`)
| Key | Default | Meaning |
|---|---|---|
| `DEFAULT_CWD` / `PROJECTS_ROOT` | the TharOS folder (when empty) | Start folder / folder `/projects` lists |
| `PERMISSION_MODE` | `auto` | Default for jobs (`/mode` overrides at runtime) |
| `CLAUDE_MODEL`, `CLAUDE_EFFORT` | empty | Empty = your normal Claude Code settings |
| `JOB_TIMEOUT_MIN` | 120 | Kill runaway jobs |
| `SESSION_MAX_TOKENS` | 80000 | Start a fresh TharOS session once the last one reached this size (0 = never). A fresh one is about 30K |
| `SESSION_IDLE_MIN` | 120 | Start a fresh TharOS session after this many idle minutes (0 = never) |
| `STOP_NOTIFY_MIN_SECONDS` | 60 | Only alert "finished" for turns longer than this |
| `NOTIFY_IDLE` | 0 | 1 = also forward Claude Code's idle reminder "Claude is waiting for your input" |
| `KEEP_AWAKE` | 1 | Prevent sleep while running |
| `SHOW_COST` | 0 | Append API cost to job summaries |

Runtime switches are commands, kept in `state/state.json`: `/clipsync on|off` (default off), `/alerts on|off` (default on).
Health alert thresholds: disk below 5% free and under 20 GB, or under 1 GB; memory at 93%+ for 3 minutes; battery 20% / 10% on battery.

Try a PC tool by hand (no Telegram, no Claude): `python tharos_pc.py call pc_windows`, or
`python tharos_pc.py call pc_snapshot "{\"window\": \"chrome\"}"`.

## Troubleshooting
| Symptom | Fix |
|---|---|
| Bot silent | Run `scripts\status.ps1` and check `logs\tharos.log` |
| `409 Conflict` in log | Another program polls the same token (the official Telegram plugin, or a second copy). Stop it. |
| Jobs fail "No conversation found" | TharOS auto-starts a new session. Use `/recent` → `/resume` with the right folder. |
| "Actions were blocked" | Permission mode denied them. Use `/mode bypassPermissions` if you trust the task. |
| No hook alerts | `/notify on`. Open `/hooks` once in Claude Code, or restart the session, so it reloads settings. |
| Stop a Monitor-connected session's live link | `python tharos_live.py disable <name>`: its watcher exits and refuses to restart (tells the session not to re-arm). `register` turns it back on. |
| Live session offline | Its Monitor expired. Ask that session to re-arm the watcher. Queued messages are kept. |
| `/takeit`: "can't attach to its console" | The session closed, or it's a chat panel without a terminal. `/live` again. |
| A session is missing from `/live` | `psutil` not installed and the session hasn't fired a hook yet: send it any prompt at the desk once. |

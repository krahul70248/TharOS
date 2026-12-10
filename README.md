# TharOS Bot 🤖📱 → 🖥

**Telegram ⇄ Claude Code bridge.** Control Claude Code on your home PC from your phone, get alerts when Claude finishes or needs you, and chat with live terminal sessions.

Owner-locked: only the paired Telegram account is obeyed.

## What it does

| You want to… | How |
|---|---|
| Ask Claude to do anything on the PC | Just send a message. A headless Claude Code job runs in the current folder, streams progress, then replies. The conversation continues until `/new`. |
| Work in a specific project | `/projects` → `/cd 3` (or `/cd D:/Projects/X`) |
| Continue a session you started at the desk | `/recent` → `/resume 2` |
| Control a Claude terminal that's open right now | `/live` → tap the session (or `/takeit 2`). Your messages are typed into it, replies come back. `/thar <msg>` asks TharOS instead. `/key esc`, `/key 1` for prompts, `/release` to hand back |
| Ask about anything said earlier | TharOS searches the whole chat history (`state/history.db`) before answering. `python tharos_history.py search "<words>"` from a terminal |
| Get told when Claude finishes or needs you | Automatic via Claude Code hooks. `/notify on|off` |
| Check the PC | `/status` (CPU/RAM/disk/GPU/battery/jobs), `/screenshot`, `/camera` (webcam photo; `/camera list`, `/camera <n>`) |
| Run a command directly | `/sh Get-Process claude` (PowerShell) |
| Move files | Send a file (caption = prompt) · `/get <path>` to download |
| Answer Claude's questions | Questions from the session you control and from TharOS jobs arrive as Telegram polls: tap an option, or type your own answer |
| Talk instead of typing | Send a voice note. It's transcribed on the PC (offline Whisper), you get the text back as 🎤 …, and it's handled exactly like a typed message: TharOS job, or the session you control |
| Have Claude operate the PC | Just ask ("open WhatsApp and send Suduu 'on my way'", "pause the music", "find my CV and send it"). Jobs drive Windows through the `tharos` tools: apps are read as numbered controls (UI Automation), clicked and typed into by number, in milliseconds per step |
| Clipboard between phone and PC | `/clip` sends the PC clipboard here (text, image or files). `/clip <text>`, a photo or file with caption `/clip`, or reply `/clip` to any message puts it on the PC clipboard. `/clipsync on` sends everything you copy on the PC (password-manager copies skipped) |
| Have TharOS remember things | Say "remember …" / "forget …", or `/remember <fact>`. `/memory` lists it all with 🗑 buttons. TharOS also notes lasting facts it learns (and tells you) |
| Reminders and scheduled jobs | `/remind 18:30 call mom`, `/remind in 20m tea`, or ask ("every weekday at 7 send me the weather"). `/reminders` lists and cancels. Reminders have 💤 snooze buttons |
| Know when something's wrong | Alerts for a nearly full disk, memory pressure, power cut / back, low battery, and the PC restarting (and whether Windows logged an unexpected shutdown). `/alerts on|off` |
| See what jobs cost | `/usage`: jobs, working time, tokens today / 7 / 30 days |
| Control the job | `/stop`, `/queue`, `/mode`, `/model`, `/effort` |

## Install

Needs Windows 10/11, Python 3.10+ (python.org, with tkinter) and Claude Code.

1. Double-click **`setup.cmd`** (no admin needed; run it again any time to repair or update). It adds
   TharOS to the Start menu, to Settings > Apps (with Uninstall), to Windows sign-in, and registers the
   Claude Code hooks. TharOS keeps running from this folder.
2. The settings window opens: paste the bot token from @BotFather (**Check** tests it), **Save**, **Start**.
3. In Telegram, send `/pair <code>` to the bot (the code is in `state\pairing_code.txt` / `logs\tharos.log`).
4. Optional: give the bot its picture: @BotFather > `/setuserpic` > send `assets\botpic.png`.

**The tray icon** sits under "Show hidden icons" on the taskbar (drag it out to keep it visible):
amber = running, grey = stopped. Left-click opens the settings; right-click has Start / Stop / Restart,
logs, received files, the TharOS folder, Start with Windows, and Quit. Opening **TharOS** from the
Start menu while it runs shows the settings window.

Light by design: the tray is about 13 MB of RAM (standard-library Win32 calls, no GUI toolkit), the
settings window only runs while it's open, and the bot itself is two `pythonw.exe` processes (a
supervisor that restarts it, and the bot).

From a terminal: `scripts\status.ps1` · `scripts\stop.ps1` · `scripts\start.ps1` · send `/restart` from
Telegram after code changes.

## Pieces

| File | Role |
|---|---|
| `tharos_bot.py` | Daemon: supervisor + Telegram long-polling bot + Claude job runner |
| `tharos_tray.pyw`, `tharos_settings.pyw`, `tharos/app.py` | Tray icon, settings window, and their start/stop/autostart/.env helpers |
| `tharos/control.py` | Local control channel (status / stop / restart) on the bot's and supervisor's lock ports |
| `scripts/make_exe.py` | Builds `TharOS.exe` / `TharOS Bot.exe` (renamed pythonw.exe with TharOS's name and icon) so Task Manager shows TharOS |
| `setup.cmd`, `scripts/install.ps1`, `scripts/uninstall.ps1`, `scripts/install_hooks.py` | Installer, uninstaller, Claude Code hook registration |
| `assets/`, `scripts/make_icons.py` | Logo: app and tray icons, Telegram bot picture (regenerate with Pillow) |
| `tharos_ask.py`, `tharos/asks.py` | Questions to you as Telegram polls (the `/takeit` hook and TharOS jobs use them) |
| `tharos_pc.py` | MCP server every TharOS job loads: PC control, clipboard, `send`, memory and schedule tools |
| `tharos/winctl.py`, `tharos/uia.py`, `tharos/clipboard.py` | Win32 windows/input/screenshots/volume/apps/file search; UI Automation snapshots; clipboard text, images and files |
| `tharos/memory.py`, `tharos/schedule.py`, `tharos/health.py`, `tharos/usage.py` | Long-term memory, reminders and scheduled tasks, PC health alerts, job usage |
| `tharos_notify.py` | CLI any script/Claude session can use to message you or send files |
| `tharos_live.py` | Connects a live interactive Claude session via a Monitor (register / watch / reply) |
| `tharos/claude_sessions.py` | Finds running Claude sessions (hook registry + process scan), reads transcripts |
| `tharos/ledger.py`, `tharos/history.py`, `tharos_history.py` | every chat message with its source; full-text history index, archives and search |
| `tharos/takeover.py`, `tharos/console_input.py` | `/takeit`: types into a session's console, streams its transcript back |
| `hooks/claude_hook.py` | Claude Code hook (SessionStart, UserPromptSubmit, Notification, Stop, SessionEnd) → session registry + Telegram alerts |
| `tharos/` | Library: Telegram API, Claude runner, formatting, state, live relay, PC tools |
| `scripts/` | start / stop / status / autostart (PowerShell) |
| `docs/` | [Architecture](docs/ARCHITECTURE.md) · [Security](docs/SECURITY.md) · [Operations](docs/OPERATIONS.md) · [Changelog](docs/CHANGELOG.md) |

## Sending updates from anywhere

```bash
python D:/Projects/TharOS_Bot/tharos_notify.py "Build passed ✅"
python D:/Projects/TharOS_Bot/tharos_notify.py --file D:/out/report.pdf --caption "Final report"
python D:/Projects/TharOS_Bot/tharos_notify.py --tag research "Synthesis done"
```

## Controlling a running Claude terminal (`/live`, `/takeit`)

Nothing to set up per session. Open Claude Code in any terminal (VS Code, Windows Terminal…) and it shows up:

1. `/live` lists every interactive Claude session running on the PC: folder, title, status (working / idle / needs you), host.
2. `/takeit <n>` takes one over. Your messages are **typed into that terminal** (the desk view stays in sync), and TharOS follows its transcript: a progress message while it works, then the reply. Things typed at the desk are reported too.
3. Permission prompts arrive as 🔔 alerts: answer with `/key 1` (yes), `/key 2` (yes, don't ask again) or `/key esc` (no). `/key esc` also interrupts Claude.
4. Claude's own commands work while you control it: `/compact`, `/clear`, … Use `//model`, `//status` for names TharOS also has.
5. `/release` hands it back (it keeps running). If the session is closed at the PC, TharOS switches back by itself.

How it works: Claude Code hooks register each session (PID, folder, transcript); a process scan also finds sessions that were open before the hooks existed. Typing uses `AttachConsole` + `WriteConsoleInput` (`tharos/console_input.py`), so it needs a real terminal: the VS Code *chat panel* has no console and can't be taken over.

## Connecting a live session with a Monitor (older method)

Ask Claude in that terminal: *"connect this session to TharOS as `<name>`"*. It runs:

1. `python tharos_live.py register <name> --desc "..."`
2. Monitor tool: `python -u tharos_live.py watch <name>`. Each Telegram message becomes an event in the session. Re-arm it when the monitor expires (max 30 min); unread messages are kept.
3. Replies: `python tharos_notify.py --tag <name> "..."`

On your phone: `/live <name>` routes your messages to that session; `/live off` goes back to headless jobs.

Requires Python 3.10+ (stdlib only; `psutil` optional for `/status`) and Claude Code CLI on PATH.

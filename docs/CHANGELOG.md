# Changelog

## Unreleased
- Fix calendar reminders losing explicit seconds when calculating the next occurrence.
- Keep the memory context within its configured character budget, even when announcing omitted facts.
- Preserve and safely escape URLs in Telegram Markdown links.

## Docs: 2026-12-10
- New README: what sets TharOS apart (taking over the real desk session, questions as polls, PC control, clipboard), a comparison with typical bridges and the official Remote Control / Channels, and screenshots from the chat (`docs/images/`, names in reply quotes replaced with "You").
- MIT license (`LICENSE`), and a Contributing section in the README.
- Issue templates (bug, feature), a pull-request checklist, and a social preview image (`assets/social-preview.png`). Code examples no longer use real project or contact names.
- `requirements.txt` now lists the optional packages behind PC control, screenshots, clipboard images and voice notes (comtypes, pywin32, mss, Pillow, faster-whisper).

## 1.8.0: 2026-12-10
- **TharOS operates the PC through its own tools.** Every job loads a TharOS MCP server (`tharos_pc.py`) that stays up for the job: open apps, read a window as numbered controls (Windows UI Automation), click, type (any language, emoji) and press keys by number, scroll, drag, screenshots, window actions, volume and media keys, lock / display off / sleep, and file search through the Windows Search index. A step takes milliseconds instead of 5-8 s of PowerShell + C# per step, and its tools are loaded up front and pre-approved, so there's no extra lookup or permission check. Click, type and key can return the new state in the same call.
- **Clipboard sync, text, images and files.** `/clip` sends the PC clipboard to the chat (text, a picture, or the copied files with a button to send them). `/clip <text>`, a photo or file with caption `/clip`, or replying `/clip` to any message puts it on the PC clipboard (files paste as files in Explorer, chats and mail). `/clipsync on` sends everything you copy on the PC, silently, skipping duplicates and copies password managers mark as private.
- **Memory.** Say "remember …" and TharOS keeps it; "forget …" removes it. What it knows is at the top of every request. It may also note lasting facts it learns (who a contact is, where a project lives) and says so. Passwords and codes are refused. `/memory` lists everything with 🗑 buttons; `/remember <fact>` adds one directly.
- **Reminders and scheduled tasks.** `/remind 18:30 call mom`, `/remind in 20m tea`, `/remind tomorrow 9:00 …`, or ask TharOS for repeating ones ("every weekday at 7 send me the weather": that one runs as a TharOS job). Reminders have 💤 10 min / 1 hour snooze buttons. `/reminders` lists and cancels. Missed while the PC was off: sent late, marked so.
- **Health alerts** (`/alerts on|off`, on by default): disk nearly full, memory pressure, power cut / power back, low battery, and "the PC restarted", saying whether Windows logged an unexpected shutdown, or "back after 2h" after sleep.
- **`/usage`**: jobs, working time, tokens and API-price cost, today / 7 / 30 days.
- **The reply streams into the progress message** as Claude writes it (✍️), so you can read it before it's finished.
- **Faster Telegram calls**: one kept-alive connection per thread, about 0.2 s per call instead of 0.7 s.
- **Faster screenshots**: `/screenshot` and `tharos_notify.py --screenshot` capture in-process (about 0.2 s instead of 2.3 s).
- Jobs are told the date's weekday too, and the new tools' safety rules: it's your real desktop, so check the window before typing, never clear text Claude didn't write, use a blank document for scratch work.

## 1.7.1: 2026-12-10
- **Faster replies.** TharOS no longer resumes one ever-growing session. Claude re-reads the whole session before its first step, and the TharOS session had reached 376K tokens: a plain "Hi" took 38 s, and each request spent 14-30 s before doing anything. A fresh session now starts once the last one passes 80K tokens (`SESSION_MAX_TOKENS`) or was idle 2 hours (`SESSION_IDLE_MIN`). The progress message says so ("🆕 Fresh session …"). The recent chat and the matching history still come with every request, so TharOS keeps the thread. A fresh session answers in a few seconds.
- A session you pick with `/resume` is kept as it is, however big. `/new` and `/cd` return to automatic fresh sessions.
- Fix: new TharOS sessions were named after the start of the context block ("TharOS · [TharOS context] Now: …") instead of your message.

## 1.7.0: 2026-12-09
- **Questions arrive as Telegram polls.** When the session you control with `/takeit` asks with Claude Code's question tool (AskUserQuestion), a `PreToolUse` hook sends each question as a poll and hands your tap back as the answer, so nothing waits in the terminal. Sessions at the desk keep the normal question UI. Unanswered for 55 minutes, the tool is declined with a note to carry on or explain.
- TharOS jobs ask the same way with the new `tharos_ask.py` (headless `claude -p` has no question tool). It waits for your answer and prints it; jobs may wait up to an hour (`BASH_MAX_TIMEOUT_MS`).
- Every poll has "✍️ Other (type it)", and while a question is open you can also just type the answer. Several-choice questions become multiple-answer polls. Option descriptions appear in a short message above the poll. Answered polls are closed, so the chat shows the choice.
- Cleaner polls: each question is one poll with who's asking and the topic in it ("❓ Documents · Series"). The separate intro message is gone. Option descriptions are only shown when they say something (not "Option A" or the label again). While a controlled session waits on your answer, its progress line says "❓ Waiting for your answer".
- TharOS jobs on this PC run on Sonnet 5.5 at medium effort (`CLAUDE_MODEL=claude-sonnet-5-5`, `CLAUDE_EFFORT=medium`). These are `claude -p` flags for TharOS jobs only; other Claude sessions and your Claude Code defaults are unchanged. The settings window lists the full model names.
- **Buttons instead of typing.** `/live` has a button per session (tap to take it, or release the one you control) and a Refresh. `/takeit` with several sessions shows that list. Under a controlled session: ⎋ Esc, 📸 Screen, 🔓 Release. Its progress message has ⎋ Interrupt. Permission prompts get ✅ Yes / ✅ Always / ❌ No. TharOS jobs show 🛑 Stop while running, and "Queued" offers Stop current / Clear queue. `/sessions` and `/recent` resume with a tap. `/mode`, `/model` and `/effort` show their options as buttons (current one ✓). `/projects` switches folder with a tap, `/shutdown` confirms with one, and `/help` has quick actions. A tap runs the same command as typing it. One-time buttons disappear once used.
- **The controlled session is pinned.** Its "🎮 Took over …" message is pinned (silently) at the top of the chat, so you always see which terminal your messages go to. On release, when the session closes on the PC, or when you take another one, it's unpinned and its buttons removed. It's tidied up after a restart too. Release it with the 🔓 Release button on the pinned message itself. (Unpinning by hand can't release it: in a private chat with a bot, your unpin only applies to your side, and the bot still sees the message pinned.)
- `scripts/install_hooks.py` registers the `PreToolUse` hook (matcher `AskUserQuestion`, 3600 s timeout). Run `setup.cmd` again, or the script, on other PCs.

## 1.6.0: 2026-12-09
- **TharOS is a Windows app now.** `setup.cmd` installs it per user (no admin): Start menu entry, Start with Windows, a Settings > Apps entry with Uninstall (`scripts/uninstall.ps1`), and the Claude Code hooks (`scripts/install_hooks.py`, idempotent, backs up `settings.json`). It replaces the old Startup shortcut and `install_autostart.ps1` / `uninstall_autostart.ps1`.
- **Tray icon** (`tharos_tray.pyw`) under "Show hidden icons": amber when running, grey when stopped, tooltip with status. Right-click: Start / Stop / Restart, Settings, logs, received files, the TharOS folder, Start with Windows, Quit. Left-click opens the settings. Standard library only (ctypes Win32), about 13 MB idle. The menu follows the dark/light theme.
- **Settings window** (`tharos_settings.pyw`, tkinter): status with Start/Stop/Restart, bot token (hidden, with a **Check** against Telegram's `getMe`), owner id, PC name, folders, permission mode, model/effort, autostart, keep-awake, session brief, idle alerts. Saving offers a restart.
- **Local control channel** (`tharos/control.py`): the supervisor and the bot answer `status`, `stop` and `restart` on their localhost lock ports, so the tray stops TharOS cleanly (with a "stopped from the PC" message) instead of killing processes. A stop takes about 4 s even during Telegram's long poll.
- **The start folder and the projects folder default to the TharOS folder**, worked out automatically (empty `DEFAULT_CWD` / `PROJECTS_ROOT`), instead of a fixed `D:/Projects`. The settings window shows the path; saving it unchanged keeps it automatic.
- Fix: "🕒 Queued (position 1). Claude is still busy" appeared for a job that started at once. `enqueue()` kept the queue list itself as its "busy" flag, and adding the new job made it true.
- Fix: a TharOS job is finished when Claude reports its result, not when its output pipe closes. A program the job started (a dev server, an app) inherits that pipe, which could hold the reply and keep TharOS "busy" until the 2-hour timeout.
- **Task Manager shows "TharOS" and "TharOS Bot", not "Python".** The installer builds two launchers (`scripts/make_exe.py`): copies of `pythonw.exe` in Python's folder with TharOS's name, version and icon (Python's code signature removed). The tray and settings run on `TharOS.exe`, the supervisor and bot on `TharOS Bot.exe`. Without them TharOS still runs on `pythonw.exe`.
- **Logo**: a dark tile with an amber "T_" prompt (`assets/`): app icon, tray icons, and a 640 px opaque Telegram bot picture (`assets/botpic.png`, set it with @BotFather `/setuserpic`). Drawn by `scripts/make_icons.py`.

## 1.5.0: 2026-12-09
- **`/thar` replaces the guessing router.** While you control a session with `/takeit`, every plain message is typed into it. Only `/thar <msg>` (or a voice note starting with "TharOS…") goes to TharOS. The Haiku routing call and the `> msg` / `@tharos` prefixes are gone (`tharos/router.py` deleted). Without a controlled session, plain messages still go to TharOS.
- **TharOS keeps and searches the whole conversation.** The ledger is no longer trimmed. It is indexed into `state/history.db` (SQLite FTS5, BM25, stdlib only) and archived to `state/history/` once it passes 2 MB. Each TharOS request starts with a `[TharOS context]` block: the controlled session, the replied-to message, the last 12 messages, and the earlier messages that best match the request with their neighbours. Messages typed into sessions and those sessions' replies are included, so TharOS knows what went where.
- New `tharos_history.py` (`search`, `show`, `recent`, `stats`), which TharOS jobs use to dig deeper.
- **Taken sessions send screenshots and files to Telegram.** Each message typed into a `/takeit` session ends with a short note: deliver images, files and reports with `tharos_notify.py --file`, not as an artifact, link or local path. App screenshots are captured first, then sent.
- Ledger messages are kept up to 4,000 characters (was 1,500).

## 1.4.1: 2026-12-09
- Claude Code's idle reminder "Claude is waiting for your input" is no longer forwarded as a 🔔 alert (it isn't a question; ✅ finished alerts already cover long turns). `NOTIFY_IDLE=1` in `.env` brings it back. Permission prompts still alert.
- `tharos_live.py disable <name>` turns a Monitor live link off for good: running watchers exit and new ones refuse to start, telling the session not to re-arm. `register` turns it back on. Used to stop the `research` session's link.

## 1.4.0: 2026-12-09
- **Talk to TharOS with voice notes.** A voice note (or round video) is transcribed on the PC (faster-whisper `medium.en`, offline, via `tharos_transcribe.py`), the text is echoed back as 🎤, and it is routed exactly like a typed message: a TharOS job, or the session you control with `/takeit` (through the same router). A caption is kept, with the transcript after it. Transcription runs on its own worker thread so the bot stays responsive. If it fails, the file is kept for your next message, as before.

## 1.3.0: 2026-12-09
- **TharOS knows what it sent and where it came from.** Every message in the chat, both ways, is recorded in `state/ledger.jsonl` (`tharos/ledger.py`) with its source: TharOS itself, a TharOS job, the `/takeit` session, a Claude session that ran `tharos_notify.py` (found through its `claude.exe` ancestor: project, session id, folder, transcript), a hook alert, or you (with where your message was routed).
- **Reply to any message to ask about it.** TharOS looks the replied-to message up in the ledger and gives its job a `[TharOS context]` block: the message, its files, its source session's folder and transcript, the session you control, and the recent chat. That works for its own messages, other sessions' messages and your own earlier ones.
- **While you control a session, TharOS checks each message first** (`tharos/router.py`). A reply to that session's message, or a follow-up of your own message to it, goes to the session; a reply to a TharOS message goes to TharOS; `> msg` forces the session and `@tharos msg` forces TharOS. Anything else gets a quick tool-less Haiku call (about 3-5 s, no saved session, hooks skipped via `THAROS_ROUTER=1`). When it picks TharOS you get a one-line reason. If the call fails it goes to the session, as before.
- Sources are visible: replies relayed from the controlled session start with its project, TharOS job replies are labelled while a session is controlled, and `tharos_notify.py` run from a session tags it with the project unless `--tag` is given. Hook alerts pass `--source`.
- TharOS jobs are told they are TharOS and how to use the context block.

## 1.2.0: 2026-12-09
- **Every Claude session on the PC is part of TharOS.** The hook now prints a brief at SessionStart (new, resumed and compacted sessions), which Claude Code adds to the session's context: "send it", "send ss", a screenshot or a file goes to your Telegram through `tharos_notify.py`, tagged with the project name, never as a link or a local path. It also says a prompt may come from Telegram (`/takeit`), where your files land (`inbox/<date>/`), and never to read `.env`. Turn it off with `THAROS_SESSION_BRIEF=0` in `.env`.
- `tharos_notify.py --screenshot` captures the whole screen and sends it (temp file deleted afterwards).
- New `tharos_transcribe.py <file>`: offline voice-note transcription (faster-whisper on the CPU, cached models only: medium.en, then small.en, small), so a session can act on a voice message sent from Telegram.

## 1.1.0: 2026-12-09
- **Control running Claude terminals from Telegram.** `/live` now lists every interactive Claude Code session on the PC (folder, title, working/idle/needs-you, VS Code or terminal), with no per-session setup. `/takeit <n>` types your messages into that terminal and streams progress and replies back from its transcript; desk-typed prompts are reported. `/key esc|1|2|enter|up|down|shift+tab…` presses keys (permission prompts, interrupt). `/release` hands it back. Unknown `/commands` go to the controlled session (`//x` forces it).
- Hook now also runs on SessionStart, UserPromptSubmit and SessionEnd, and records each session in `state/claude_sessions/`. No alerts for a session you are controlling (the bot streams it).
- New modules: `tharos/claude_sessions.py`, `tharos/takeover.py`, `tharos/console_input.py`.

## 1.0.0: 2026-12-09
- Initial build: Telegram bot daemon with supervisor, owner pairing, and headless Claude Code jobs (streamed progress, session continuity, queue, stop, timeout).
- Commands: `/status`, `/screenshot`, `/sh`, `/projects`, `/cd`, `/ls`, `/get`, file uploads, `/sessions`, `/recent`, `/resume`, `/mode`, `/model`, `/effort`, `/notify`, `/live`, `/to`, `/restart`, `/shutdown`.
- Claude Code hooks (`Notification`, `Stop`) → Telegram alerts, installed in `~/.claude/settings.json`.
- Live-session relay (`tharos_live.py`) + `tharos_notify.py` CLI.
- First live session connected: `research` (CoreBanking LLM research terminal).

## 1.0.1: 2026-12-09
- Fix `/screenshot` crashing with `UnicodeEncodeError` on Windows: the 🖥 emoji was inside the `time.strftime` format string, which Windows encodes with the locale codec. The emoji is now added outside `strftime`.
- New `/camera` (alias `/cam`): webcam photo sent like `/screenshot`. `/camera list` lists cameras; `/camera <n>` or `/camera <name part>` picks one. Uses ffmpeg DirectShow; flags very dark images.

### Fixed (live link)
- `tharos_live.py watch` crashed with `UnicodeEncodeError` when relaying a message on a cp1252 console (the `→` in each event line). The watcher now writes UTF-8 to stdout.

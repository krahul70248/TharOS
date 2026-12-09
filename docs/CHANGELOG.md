# Changelog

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

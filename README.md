<p align="center">
  <img src="assets/tharos.png" width="96" alt="TharOS logo">
</p>

<h1 align="center">TharOS</h1>

<p align="center">
  <b>Your Windows PC and the Claude Code terminals running on it, in your pocket.</b><br>
  Take over the <i>actual</i> Claude Code session open at your desk from Telegram, answer its questions as polls,<br>
  and let Claude operate your PC: apps, clipboard, files, reminders, alerts.
</p>

<p align="center">
  <img src="docs/images/takeit-sessions.png" width="32%" alt="Pick a running Claude session and take it over">
  <img src="docs/images/takeit-progress.png" width="32%" alt="Live progress from the session you control, and what was typed at the desk">
  <img src="docs/images/question-poll.png" width="32%" alt="Claude's question arrives as a Telegram poll">
</p>

---

## Why this isn't "just another Claude ⇄ Telegram bridge"

There are many bots that send a prompt to `claude -p` and post the answer back. Anthropic also ships
Remote Control and Channels for reaching a session from your phone. TharOS does that too, but it was
built around what they don't do. (Comparison from their public docs and READMEs as of Dec 2026; "–" means
not that we know of.)

| | Typical Telegram bridge | Official Remote Control / Channels | **TharOS** |
|---|---|---|---|
| Runs on | macOS / Linux, usually through **tmux** | the session you started with the feature on | **Windows, natively**: no tmux, no WSL |
| Reach a session that's **already open at your desk**, started normally | only if it runs inside tmux; many start new headless sessions | sessions where you turned it on | ✅ **`/takeit`**: any Claude Code terminal, nothing set up beforehand |
| Desk and phone stay **one session, one context** | with tmux | ✅ | ✅ typed into the real console; nothing is forked |
| See what's **typed at the desk** while you're away | – | – | ✅ "🖥 Typed at the PC" |
| Claude's **multiple-choice questions** | usually typed answers | in the app | ✅ **native Telegram polls**, plus "type your own" |
| **Permission prompts** | some have buttons | in the app | ✅ Yes / Always / No buttons |
| Claude **operates the PC** (apps, clicks, typing) | – | – | ✅ UI Automation tools, milliseconds per step |
| **Clipboard** between phone and PC | – | – | ✅ text, **images and files**, both ways |
| Remembers the **whole chat** and facts about you | – | – | ✅ full-text history + long-term memory |
| Reminders, scheduled jobs, **power-cut / disk / restart alerts** | – | – | ✅ |
| Install | scripts | built in | **`setup.cmd`**: tray app, Start menu, auto-start, uninstaller |

## Highlights

### 🎮 Take over the Claude Code session at your desk: `/takeit`

You left Claude working in VS Code or Windows Terminal and walked away. `/live` lists every Claude Code
session running on the PC (folder, title, working / idle / needs you), each with a button. Tap one, and
your Telegram messages are **typed into that terminal**: the same session, the same context, and the desk
view stays in sync. Its progress streams back while it works and its reply arrives when it's done.

<p align="center">
  <img src="docs/images/takeit-sessions.png" width="45%" alt="/live: running sessions with a button each, then 'Took over'">
  <img src="docs/images/takeit-pinned.png" width="45%" alt="The controlled session is pinned; the result arrives with a screenshot">
</p>

- **It's really the desk session.** A second `claude --resume` would fork the conversation, and the desk would
  never see your phone's messages. TharOS instead writes keystrokes into the terminal's console
  (`AttachConsole` + `WriteConsoleInputW`, a single paste-like burst), so there's one session and one history.
- **Replies come from the transcript**, not by scraping the screen: every step, tool call and final answer
  is read from the session's `.jsonl`, with a progress message edited live (⏳ steps, 🔧 current tool,
  ✍️ the reply as it's written).
- **What's typed at the desk shows up too** ("🖥 Typed at the PC"), so you know what changed while you were away.
- **Permission prompts** arrive with ✅ Yes / ✅ Always / ❌ No buttons. ⎋ Esc interrupts. Claude's own slash
  commands (`/compact`, `/clear`…) pass through.
- **The controlled session is pinned** at the top of the chat, so you always know where your messages go.
  `/thar <msg>` asks TharOS itself instead, and `/release` hands the session back.

<p align="center"><img src="docs/images/takeit-progress.png" width="60%" alt="Live progress and 'Typed at the PC'"></p>

### ❓ Claude's questions become Telegram polls

When the session you control uses Claude Code's question tool (AskUserQuestion), a `PreToolUse` hook turns
each question into a **native Telegram poll** and hands your tap back to Claude as the answer. Nothing waits
in the terminal. Every poll has "✍️ Other (type it)", and questions with several choices become multi-answer
polls. TharOS's own headless jobs ask the same way.

<p align="center"><img src="docs/images/question-poll.png" width="55%" alt="A Claude question as a poll, answered with one tap"></p>

### 🖱 Claude operates your PC, fast

Every TharOS job loads its own MCP server (`tharos_pc.py`) that drives Windows through **UI Automation**.
A window becomes a numbered list of its real controls (`[12] Button "Send"`, `[4] Edit "Search" = '…'`),
read in one cached call (0.05–0.5 s). Claude clicks and types by number, and can check the result in the same
call. Each step takes milliseconds, where a PowerShell script per step took seconds, and it's exact
where reading a screenshot is guesswork. Screenshots are still there to check visuals.

<p align="center">
  <img src="docs/images/pc-control.png" width="45%" alt="Claude wrote ASCII art into a file in VS Code and sent a screenshot">
  <img src="docs/images/song.png" width="50%" alt="Asking what's playing on the PC">
</p>

Open apps, read and click any window, type in any language (Sinhala, emoji…), keys and shortcuts, scroll,
drag, volume and media keys, lock / display off / sleep, and instant file search through the Windows Search
index. Tools come pre-approved and loaded up front, so there's no extra lookup or permission check.
Claude is told it's your real desktop: check the window before typing, never clear text it didn't write,
and ask before anything destructive or that messages other people.

### 📋 Clipboard between phone and PC: text, images, files

`/clip` sends the PC clipboard to your phone: text you can copy with one tap, a picture, or the copied files
(with a button to send them). Going the other way, `/clip <text>`, a photo or file with the caption `/clip`,
or replying `/clip` to any message puts it on the PC clipboard. Files paste as real files in Explorer,
chats and mail. `/clipsync on` sends everything you copy on the PC as you copy it, skipping duplicates
and anything a password manager marks as private.

<p align="center"><img src="docs/images/clipboard.png" width="60%" alt="PC clipboard image and text arriving on the phone; /clipsync"></p>

### 🎤 Talk to it

Send a voice note: it's transcribed **offline on the PC** (faster-whisper), echoed back as 🎤 text, and
handled like a typed message, whether it goes to TharOS or to the session you control. Start with
"TharOS, …" to send it to TharOS while you control a session.

<p align="center"><img src="docs/images/voice-note.png" width="60%" alt="A voice note transcribed and answered"></p>

### 🧠 Memory, reminders and a chat it never forgets

- **Long-term memory.** Say "remember …" (or `/remember`) and it's included in every future request;
  "forget …" removes it. TharOS may also note lasting facts it learns (who a contact is, where a project
  lives) and says so. It refuses passwords and codes. `/memory` lists everything with 🗑 buttons.
- **The whole chat is searchable.** Every message, both ways, including ones typed into controlled sessions
  and their replies, is indexed (SQLite FTS5). Reply to any old message and ask about it, or ask "what did
  we decide about X last week".
- **Reminders and scheduled jobs.** `/remind 18:30 call mom`, `/remind in 20m tea`, or just say it: "I have an
  assignment tomorrow at 7PM", "every weekday at 7 send me the weather" (that one runs as a TharOS job).
  Reminders have 💤 snooze buttons. Ones missed while the PC was off still arrive, marked late.

<p align="center"><img src="docs/images/reminders.png" width="60%" alt="Reminders set from a plain sentence"></p>

### 🩺 Know when something's wrong at home

Alerts for a nearly full disk, sustained memory pressure, **power cut and power back** (on battery),
low battery, and **"the PC restarted"**, saying whether Windows logged an *unexpected* shutdown, or
"back after 2h" after sleep. `/alerts on|off`.

<p align="center"><img src="docs/images/health-alerts.png" width="50%" alt="Disk almost full alerts after a restart"></p>

### ⚡ And it's quick

- Short sessions: a new TharOS session starts once the last one gets big or sits idle, so replies start in
  seconds instead of re-reading hundreds of thousands of tokens. The context block with recent chat, matching
  history and memory carries the thread over.
- One kept-alive connection to Telegram per thread (≈0.2 s per call, not 0.7 s). In-process screenshots
  (≈0.2 s, not 2.3 s). The reply streams into the progress message as it's written.

## Everything else

| You want to… | How |
|---|---|
| Ask Claude to do anything on the PC | Just send a message. A headless Claude Code job runs in the current folder, streams progress, then replies |
| Work in a project | `/projects` → tap one (or `/cd D:/Projects/X`) |
| Continue a session from the desk, headlessly | `/recent` → tap one (`/resume`) |
| Check the PC | `/status` (CPU, RAM, disk, GPU, battery, jobs), `/screenshot`, `/camera` (webcam photo) |
| Run a command directly | `/sh Get-Process claude` (PowerShell) |
| Move files | Send a file (its caption is the prompt) · `/get <path>` to download |
| Get told when any Claude session finishes or needs you | Automatic through Claude Code hooks · `/notify on|off` |
| See what jobs cost | `/usage`: jobs, working time, tokens, today / 7 / 30 days |
| Control a job | `/stop`, `/queue`, `/mode`, `/model`, `/effort` |
| Message yourself from any script | `python tharos_notify.py "Build passed ✅"` · `--file report.pdf` · `--screenshot` |

## Install

Needs **Windows 10/11**, **Python 3.10+** (python.org, with tkinter), **[Claude Code](https://claude.com/claude-code)**
signed in, and a Telegram bot token from [@BotFather](https://t.me/BotFather).

1. `python -m pip install -r requirements.txt` for PC control, screenshots, voice notes and health details.
   The core runs on the standard library alone.
2. Double-click **`setup.cmd`** (no admin needed; run it again to repair or update). It adds TharOS to the
   Start menu, to Settings > Apps (with Uninstall), to Windows sign-in, and registers the Claude Code hooks.
   TharOS runs from this folder.
3. The settings window opens: paste the bot token (**Check** tests it), **Save**, **Start**.
4. In Telegram, send `/pair <code>` to your bot (the code is in `state\pairing_code.txt` and `logs\tharos.log`).
   From then on only your account is obeyed.
5. Optional: set the bot's picture: @BotFather → `/setuserpic` → send `assets\botpic.png`.

The **tray icon** (under "Show hidden icons") is amber while TharOS runs. Left-click for settings; right-click
for Start / Stop / Restart, logs, received files and Quit. It's light: the tray is about 13 MB of RAM, and the
bot about 70 MB at rest.

## How it works

```
 📱 Telegram (owner only) ── long-poll ──► tharos_bot.py (supervisor + bot, the token's only poller)
                                              ├─ TharOS jobs:  claude -p --resume … + tharos_pc.py (MCP: PC tools,
                                              │                clipboard, send, memory, schedule)
                                              ├─ /takeit:      WriteConsoleInput into the chosen terminal,
                                              │                its transcript streamed back
                                              └─ threads:      reminders · health · clipboard sync · history index
 Any Claude Code session ── hooks ──► hooks/claude_hook.py: session registry, alerts, AskUserQuestion → poll
```

Details and design decisions: [Architecture](docs/ARCHITECTURE.md) · [Operations](docs/OPERATIONS.md) ·
[Security](docs/SECURITY.md) · [Changelog](docs/CHANGELOG.md)

<details>
<summary><b>Files</b></summary>

| File | Role |
|---|---|
| `tharos_bot.py` | Supervisor + Telegram bot + Claude job runner |
| `tharos_pc.py` | MCP server every TharOS job loads: PC control, clipboard, `send`, memory and schedule tools |
| `tharos/takeover.py`, `tharos/console_input.py` | `/takeit`: types into a session's console, streams its transcript back |
| `hooks/claude_hook.py` | Claude Code hooks → session registry, Telegram alerts, AskUserQuestion as polls |
| `tharos/winctl.py`, `tharos/uia.py`, `tharos/clipboard.py` | Win32 windows/input/screenshots/volume/apps/file search; UI Automation; clipboard |
| `tharos/memory.py`, `tharos/schedule.py`, `tharos/health.py`, `tharos/usage.py` | Memory, reminders and tasks, health alerts, usage |
| `tharos/ledger.py`, `tharos/history.py`, `tharos_history.py` | Every message with its source; full-text history and search |
| `tharos_ask.py`, `tharos/asks.py` | Questions as Telegram polls |
| `tharos_notify.py` | Message or send files to yourself from any script or session |
| `tharos_tray.pyw`, `tharos_settings.pyw`, `tharos/app.py` | Tray icon and settings window |
| `setup.cmd`, `scripts/` | Installer, uninstaller, hook registration, named launchers, icons |

</details>

## Security

TharOS can do anything on the PC that you can, so **access to your Telegram account equals access to
your PC**. It obeys only the paired account in a private chat, opens no inbound ports (outbound HTTPS only),
keeps the token in a git-ignored `.env`, and defaults to Claude Code's `auto` permission mode. Turn on
Telegram two-step verification. More in [SECURITY.md](docs/SECURITY.md).

## Contributing

Contributions are welcome! Bug reports, ideas and pull requests all help. Some good places to start:

- **Try it on your setup** and open an issue for anything that breaks: other terminals, Windows versions,
  keyboard layouts, multiple monitors, apps whose UI Automation tree is thin.
- **New PC tools** for `tharos_pc.py`, or recipes for apps people use every day.
- **Other platforms**: `/takeit` and the PC tools are Windows-only today; macOS/Linux equivalents would be great.
- **Docs and translations.**

Before opening a pull request, please run `python -m py_compile tharos/*.py *.py hooks/*.py`, test the change
from Telegram, and add a line to [docs/CHANGELOG.md](docs/CHANGELOG.md) for anything users will notice.
Test anything that types, clicks or clears on a window you create yourself, never on an app holding real
documents. Keep the core on the Python standard library; optional features may use the packages in
`requirements.txt`. For larger changes, open an issue first so we can agree on the approach.

## License

[MIT](LICENSE) © 2026 tharushaudana

#!/usr/bin/env python
"""TharOS Bot: Telegram <-> Claude Code bridge daemon.

Run modes:
  python tharos_bot.py            # supervisor (default): runs the bot and restarts it if it crashes
  python tharos_bot.py --run      # the bot itself (single instance)
  pythonw tharos_bot.py           # same as default, no console window (used by autostart)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import __version__  # noqa: E402
from tharos import asks  # noqa: E402
from tharos import claude_sessions as cs  # noqa: E402
from tharos import control  # noqa: E402
from tharos.control import LOCK_PORT_BOT, LOCK_PORT_SUPERVISOR  # noqa: E402
from tharos import history  # noqa: E402
from tharos import ledger  # noqa: E402
from tharos import live  # noqa: E402
from tharos import memory  # noqa: E402
from tharos import schedule  # noqa: E402
from tharos import usage  # noqa: E402
from tharos.health import Health  # noqa: E402
from tharos import system_tools as st  # noqa: E402
from tharos.claude_runner import ClaudeJob  # noqa: E402
from tharos.takeover import TakeOver, valid_keys  # noqa: E402
from tharos.config import (ENV_PATH, INBOX_DIR, LOG_DIR, PERMISSION_MODES, STATE_DIR,  # noqa: E402
                           Config, load_config)
from tharos.formatting import esc, fmt_duration  # noqa: E402
from tharos.messaging import edit_html, send_file, send_html, send_markdown  # noqa: E402
from tharos.state import State  # noqa: E402
from tharos.telegram_api import Bot, TelegramError  # noqa: E402

EXIT_RESTART, EXIT_SHUTDOWN = 3, 10
CREATE_NO_WINDOW = 0x08000000
log = logging.getLogger("tharos")

HELP = """<b>🤖 TharOS: Claude Code remote</b>
Just type a message and Claude Code works on it on your PC. The conversation continues until you send /new.

<b>Claude</b>
/new [name]: start a fresh Claude session
/sessions: sessions started from Telegram
/recent: latest Claude sessions on the PC (terminal too)
/resume &lt;n|id&gt;: continue a session from the last list
/stop: kill the running job · /queue: show queued prompts
/mode [auto|acceptEdits|bypassPermissions|plan]: permission mode
/model [opus|sonnet|haiku|default] · /effort [low…max|default]

<b>Files &amp; folders</b>
/projects: list projects (tap one to work there)
/cd &lt;path&gt; · /pwd · /ls [path]
/get &lt;path&gt;: download a file from the PC
Send a file or photo to upload it (the caption becomes the prompt)
🎤 Send a voice note to talk: it's transcribed on the PC and handled like a typed message

<b>PC</b>
/status: CPU, RAM, disk, GPU, battery, jobs
/sh &lt;command&gt;: run PowerShell directly
/screenshot: capture the screen
/camera: webcam photo · /camera list · /camera &lt;n&gt;

<b>Claude terminals on the PC</b>
/live: Claude sessions running on the PC right now
/takeit &lt;n&gt;: control one from here (your messages are typed into it)
/key esc|1|2|enter|up|down|shift+tab: press keys in it
/release: hand it back to the PC
While controlling: every message goes to that session. <code>/thar msg</code> asks TharOS instead
(or start a voice note with "TharOS…"). Other /commands go to the session (//model for clashes)
TharOS remembers the whole chat: it searches past messages before answering, and you can reply
to any message to ask about it
/notify on|off: Claude Code finish/attention alerts
/live &lt;name&gt; · /to &lt;name&gt; &lt;msg&gt;: Monitor-connected sessions

<b>Clipboard (text, images, files)</b>
/clip: get the PC clipboard here
/clip &lt;text&gt;, a photo or file with caption /clip, or reply /clip to any message: copy it to the PC
/clipsync on|off: send me everything I copy on the PC (passwords from password managers are skipped)

<b>Memory, reminders, health</b>
/memory: what TharOS remembers about you (tap to forget) · /remember &lt;fact&gt;
Or just say "remember …" / "forget …" to TharOS
/remind 18:30 call mom · /remind in 20m tea · /reminders
For repeating ones just ask: "every weekday at 7 send me the weather"
/alerts on|off: disk full, power cut, PC restarted · /usage: jobs, time, tokens

/ping · /restart · /shutdown confirm"""

# Added to every message typed into a /takeit session. That session may have started before TharOS
# briefed it (or never got the SessionStart brief), and without this it answers "send me a screenshot"
# with an artifact, a link or a local path, which the owner can't open from their phone.
TAKE_BRIEF = (
    "\n\n[Sent from the owner's phone via TharOS (Telegram). Your final reply is relayed there automatically. "
    "To deliver a screenshot, image, file or report, send it to their Telegram, not as an artifact, link or "
    f'local path: python "{(ROOT / "tharos_notify.py").as_posix()}" --file "<absolute path>" --caption "<what it is>"'
    " (repeat --file for more; --screenshot captures the PC screen). For a screenshot of an app or page you "
    "are working on, capture it yourself first (e.g. a headless browser), then send the image. When you need "
    "the owner to choose, use AskUserQuestion: they answer it as a poll on Telegram.]"
)

# Buttons shown in several places (rows of (label, command); "!" = remove the buttons once tapped).
TAKE_BUTTONS = [[("⎋ Esc", "/key esc"), ("📸 Screen", "/screenshot"), ("🔓 Release", "!/release")]]
PROMPT_BUTTONS = [[("✅ Yes", "!/key 1"), ("✅ Always", "!/key 2"), ("❌ No", "!/key esc")]]
LIVE_BUTTON = [[("🖥 Running sessions", "/live")]]
JOB_BUTTONS = [[("🛑 Stop", "!/stop")]]
HELP_BUTTONS = [[("🖥 Sessions", "/live"), ("📊 Status", "/status"), ("📸 Screen", "/screenshot")],
                [("📋 Clipboard", "/clip"), ("🧠 Memory", "/memory"), ("⏰ Reminders", "/reminders")],
                [("📂 Projects", "/projects"), ("🧠 Model", "/model"), ("🔐 Mode", "/mode")]]

BOT_COMMANDS = [
    ("help", "Show commands"), ("status", "PC + Claude status"), ("new", "Start a fresh Claude session"),
    ("sessions", "Telegram-started sessions"), ("recent", "Recent Claude sessions on the PC"),
    ("resume", "Resume a session: /resume <n|id>"), ("stop", "Stop the running job"),
    ("queue", "Show queued prompts"), ("projects", "List projects"), ("cd", "Change folder"),
    ("pwd", "Current folder"), ("ls", "List files"), ("get", "Download a file"),
    ("sh", "Run a PowerShell command"), ("screenshot", "Screenshot of the PC"),
    ("camera", "Webcam photo: /camera [list|n]"),
    ("mode", "Permission mode"), ("model", "Claude model"), ("effort", "Effort level"),
    ("live", "Claude sessions running on the PC"), ("takeit", "Control a running Claude session"),
    ("key", "Press keys in it: esc, 1, 2…"), ("release", "Hand the session back"),
    ("to", "Message a Monitor-connected session"), ("thar", "Ask TharOS (while controlling a session)"),
    ("clip", "PC clipboard: get it, or /clip <text> to set"), ("clipsync", "Send PC copies here: on|off"),
    ("memory", "What TharOS remembers"), ("remember", "Remember a fact: /remember <fact>"),
    ("remind", "Reminder: /remind 18:30 call mom"), ("reminders", "Reminders and scheduled tasks"),
    ("usage", "Jobs, time and tokens"), ("alerts", "PC health alerts on/off"),
    ("notify", "Claude Code alerts on/off"), ("ping", "Is TharOS alive?"), ("restart", "Restart TharOS"),
]


# --------------------------------------------------------------------------- utilities

def setup_logging(name: str) -> None:
    handler = RotatingFileHandler(LOG_DIR / f"{name}.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stdout is not None and hasattr(sys.stdout, "isatty") and sys.stdout.isatty():
        root.addHandler(logging.StreamHandler(sys.stdout))


def single_instance(port: int) -> socket.socket | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        return sock
    except OSError:
        sock.close()
        return None


def set_env_value(key: str, value: str) -> None:
    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    if re.search(rf"^{key}=.*$", text, flags=re.M):
        text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\n{key}={value}\n"
    ENV_PATH.write_text(text, encoding="utf-8")


def safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "file"
    return name[:120]


# --------------------------------------------------------------------------- the bot

class TharOS:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.bot = Bot(cfg.token)
        self.state = State()
        self.owner = cfg.owner_id
        self.jobs: queue.Queue = queue.Queue()
        self.pending: list[dict] = []
        self.current: ClaudeJob | None = None
        self.current_item: dict | None = None
        self.take: TakeOver | None = None      # live terminal session driven via /takeit
        self.voice_jobs: queue.Queue = queue.Queue()   # voice notes waiting to be transcribed
        self.fired: dict[str, dict] = {}       # reminders sent since start, by id (for their snooze buttons)
        self.clip_own_seq = 0                  # clipboard change made by TharOS itself (/clipsync skips it)
        self.await_text: str | None = None     # poll id whose "✍️ Other" answer you're typing (tharos/asks.py)
        self.stop_event = threading.Event()
        self.exit_code = 0
        self.started = time.time()
        self.pair_code = None
        if self.owner is None:
            code_file = STATE_DIR / "pairing_code.txt"
            if not code_file.exists():
                code_file.write_text(secrets.token_hex(3).upper(), encoding="utf-8")
            self.pair_code = code_file.read_text(encoding="utf-8").strip()
            log.warning("Not paired. Send '/pair %s' to the bot from your Telegram account.", self.pair_code)

    # ---- settings accessors
    def cwd(self) -> str:
        return self.state.get("cwd") or self.cfg.default_cwd

    def mode(self) -> str:
        return self.state.get("mode") or self.cfg.permission_mode

    def model(self) -> str:
        return self.state.get("model") or self.cfg.model

    def effort(self) -> str:
        return self.state.get("effort") or self.cfg.effort

    # ---- sending
    # Every message is recorded in the ledger (tharos/ledger.py) with where it came from, so a reply
    # to it later can be understood. `source` defaults to TharOS itself.
    def say(self, html_text: str, reply_to: int | None = None, silent: bool = False,
            source: dict | None = None, buttons=None) -> int | None:
        """Send HTML. buttons: rows of (label, command) shown under the message (tharos/messaging.keyboard)."""
        if self.owner is None:
            return None
        try:
            mid = send_html(self.bot, self.owner, html_text, reply_to, silent, buttons=buttons)
        except TelegramError as e:
            log.error("send failed: %s", e)
            return None
        ledger.record(mid, "out", source, re.sub(r"<[^>]+>", "", html_text).replace("&lt;", "<")
                      .replace("&gt;", ">").replace("&amp;", "&"))
        return mid

    def say_md(self, md: str, reply_to: int | None = None, source: dict | None = None) -> None:
        try:
            ids = send_markdown(self.bot, self.owner, md, reply_to)
        except TelegramError as e:
            log.error("send_markdown failed: %s", e)
            return
        ledger.record(ids, "out", source, md)

    def send_doc(self, path, caption: str | None = None, reply_to: int | None = None,
                 as_photo: bool | None = None, source: dict | None = None) -> int:
        mid = send_file(self.bot, self.owner, path, caption=caption, reply_to=reply_to, as_photo=as_photo)
        ledger.record(mid, "out", source, caption or "", files=[str(path)])
        return mid

    def edit(self, message_id: int | None, html_text: str, buttons=None) -> None:
        if not message_id:
            return
        try:
            edit_html(self.bot, self.owner, message_id, html_text, buttons)
        except TelegramError as e:
            log.debug("edit failed: %s", e)

    def react(self, message_id: int, emoji: str = "👀") -> None:
        try:
            self.bot.call("setMessageReaction", {"chat_id": self.owner, "message_id": message_id,
                                                 "reaction": [{"type": "emoji", "emoji": emoji}]}, retries=1)
        except TelegramError:
            pass

    def typing(self) -> None:
        try:
            self.bot.call("sendChatAction", {"chat_id": self.owner, "action": "typing"}, retries=0, timeout=10)
        except TelegramError:
            pass

    # ---- main loop
    def run(self) -> int:
        if self.cfg.keep_awake:
            st.keep_awake(True)
        try:
            self.bot.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in BOT_COMMANDS]})
        except TelegramError as e:
            log.warning("setMyCommands failed: %s", e)
        threading.Thread(target=self.worker, name="claude-worker", daemon=True).start()
        threading.Thread(target=self.voice_worker, name="voice-worker", daemon=True).start()
        threading.Thread(target=self.history_worker, name="history-sync", daemon=True).start()
        threading.Thread(target=self.scheduler_worker, name="scheduler", daemon=True).start()
        threading.Thread(target=self.health_worker, name="health", daemon=True).start()
        threading.Thread(target=self.clipsync_worker, name="clipsync", daemon=True).start()
        if self.owner:
            self.say(f"🟢 <b>TharOS online</b> · {esc(self.cfg.host_label)} · v{__version__}\n"
                     f"📂 {esc(self.cwd())} · 🔐 {esc(self.mode())}", silent=True)
            self.restore_take()
        try:
            asks.prune()
        except Exception:
            pass
        try:
            cs.prune_registry()
        except Exception:
            log.exception("prune_registry failed")
        offset = self.state.get("offset", 0)
        conflict_warned = False
        while not self.stop_event.is_set():
            try:
                updates = self.bot.call("getUpdates", {"offset": offset, "timeout": 30,
                                                       "allowed_updates": ["message", "edited_message", "poll_answer", "callback_query"]},
                                        timeout=45, retries=0)
                conflict_warned = False
            except TelegramError as e:
                if e.code == 409:
                    if not conflict_warned:
                        log.error("409 Conflict: another program is polling this bot token "
                                  "(official Telegram plugin or a second TharOS?). Retrying.")
                        conflict_warned = True
                    time.sleep(10)
                else:
                    log.warning("getUpdates failed: %s", e)
                    time.sleep(3)
                continue
            for upd in updates:
                offset = upd["update_id"] + 1
                self.state.set(offset=offset)
                try:
                    self.handle_update(upd)
                except Exception as e:  # never let one bad update kill the bot
                    log.exception("update handling failed")
                    self.say(f"💥 Internal error: <code>{esc(e)}</code>")
        try:
            self.bot.call("getUpdates", {"offset": offset, "timeout": 0}, retries=1)  # confirm last update
        except TelegramError:
            pass
        return self.exit_code

    def handle_update(self, upd: dict) -> None:
        if upd.get("poll_answer"):
            return self.on_poll_answer(upd["poll_answer"])
        if upd.get("callback_query"):
            return self.on_button(upd["callback_query"])
        msg = upd.get("message") or upd.get("edited_message")
        if not msg or msg.get("pinned_message"):  # the "pinned a message" notice for the session pin
            return
        user = msg.get("from") or {}
        chat = msg.get("chat") or {}
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if self.owner is None:
            self.try_pair(user, chat, text)
            return
        if user.get("id") != self.owner or chat.get("type") != "private":
            log.warning("Ignored message from unauthorized user id=%s username=%s",
                        user.get("id"), user.get("username"))
            return
        mid = msg["message_id"]
        files = self.collect_files(msg, mid)
        rt = msg.get("reply_to_message")
        if rt and not files and re.fullmatch(r"/clip(@\w+)?", text, flags=re.I):
            # Reply /clip to a message: its photo or file, else its text, goes to the PC clipboard.
            if rt.get("photo") or rt.get("document"):
                files = self.collect_files(rt, rt["message_id"])
            elif rt.get("text") or rt.get("caption"):
                text = "/clip " + (rt.get("text") or rt.get("caption"))
        reply = self.replied_to(msg)
        rto = reply.get("mids", [None])[0] if reply else None
        voice = self.voice_file(msg, files)
        if text.startswith("/"):
            head, arg = (re.split(r"\s+", text, maxsplit=1) + [""])[:2]
            if head[1:].split("@")[0].lower() in ("thar", "tharos"):   # always TharOS, never the session
                if voice:
                    self.voice_jobs.put((mid, files, voice, arg.strip(), reply, "tharos"))
                    return
                return self.ask_tharos(arg.strip(), files, mid, reply)
            ledger.record(mid, "in", {"kind": "user"}, text, files, rto, routed="command")
            return self.run_command(text, mid, files)
        if voice:                              # talk by voice: transcribed off the polling thread, then routed
            self.voice_jobs.put((mid, files, voice, text, reply, None))
            return
        if files and not text:
            ledger.record(mid, "in", {"kind": "user"}, "", files, rto, routed="pending files")
            pend = self.state.get("pending_files", []) + files
            self.state.set(pending_files=pend)
            self.say("📎 Saved on PC:\n" + "\n".join(f"<code>{esc(f)}</code>" for f in files)
                     + "\nThey'll be attached to your next message.", mid)
            return
        if not text:
            return
        self.dispatch_text(text, files, mid, reply)

    def run_command(self, text: str, mid: int | None, files: list[str]) -> None:
        """Run a /command, typed or from a button."""
        head, arg = (re.split(r"\s+", text, maxsplit=1) + [""])[:2]
        taking = self.state.get("route") == "take"
        if text.startswith("//") and taking:   # "//model sonnet" -> "/model sonnet" typed into the session
            return self.take_message(text[1:], files, mid)
        cmd = head[1:].split("@")[0].lower()
        handler = getattr(self, f"cmd_{cmd}", None)
        if handler:
            log.info("command /%s %s", cmd, arg[:80])
            handler(arg.strip(), mid, files)
        elif taking:                           # not a TharOS command: a Claude Code slash command for the session
            self.take_message(text, files, mid)
        else:
            self.say(f"Unknown command <code>/{esc(cmd)}</code>. Send /help", mid)

    # ---- buttons (inline keyboards): a tap runs the command in its data
    def on_button(self, cq: dict) -> None:
        if (cq.get("from") or {}).get("id") != self.owner:
            return
        data = cq.get("data") or ""
        msg = cq.get("message") or {}
        mid = msg.get("message_id")
        try:
            self.bot.call("answerCallbackQuery", {"callback_query_id": cq["id"]}, retries=1)
        except TelegramError:
            pass
        once = data.startswith("!")
        data = data.lstrip("!")
        if once and mid:                       # one-shot buttons go away once used
            try:
                self.bot.call("editMessageReplyMarkup", {"chat_id": self.owner, "message_id": mid,
                                                         "reply_markup": {"inline_keyboard": []}}, retries=1)
            except TelegramError:
                pass
        if not data.startswith("/"):
            return
        log.info("button %s", data[:64])
        self.run_command(data, mid, [])        # its reply is recorded in the ledger as usual

    def dispatch_text(self, text: str, files: list[str], mid: int, reply: dict | None) -> None:
        """Route a plain (non-command) message. Nothing is guessed: while a session is controlled
        (/takeit) it goes to that session; only /thar sends a message to TharOS then.
        Right after you pick "✍️ Other" in a question poll, the message is that answer instead."""
        rto = reply.get("mids", [None])[0] if reply else None
        rec = None
        if self.await_text and not files:
            rec = asks.read(self.await_text)
            self.await_text = None
        elif not files:                        # a question is waiting on you: typing answers it
            taking = self.state.get("route", "claude") == "take"
            open_ = [a for a in asks.open_asks() if ((a.get("source") or {}).get("kind") == "take") == taking]
            rec = min(open_, key=lambda a: a.get("asked", 0)) if open_ else None
        if rec and rec.get("answer") is None and not rec.get("closed"):
            asks.record_text(rec, text)
            ledger.record(mid, "in", {"kind": "user"}, text, None, rto, routed="answer",
                          extra={"poll_id": rec["poll_id"], "question": rec["question"]})
            self.close_poll(rec)
            self.react(mid, "👍")
            return
        route = self.state.get("route", "claude")
        if route == "take":
            extra = None
            if self.take is not None:
                s = self.take.s
                extra = {"routed_take": {"pid": s.pid, "sid": s.sid or "", "project": s.project}}
            ledger.record(mid, "in", {"kind": "user"}, text, files, rto, routed="take", extra=extra)
            self.take_message(text, files, mid)
        elif route.startswith("live:"):
            ledger.record(mid, "in", {"kind": "user"}, text, files, rto, routed=route)
            self.deliver_live(route[5:], text, files, mid)
        else:
            self.ask_tharos(text, files, mid, reply)

    def ask_tharos(self, text: str, files: list[str], mid: int, reply: dict | None) -> None:
        """A request for TharOS itself: a Claude job whose prompt starts with the relevant history."""
        if not text and not files and not self.state.get("pending_files"):
            return self.say("Usage: <code>/thar your question or task</code>\nIt goes to TharOS itself, "
                            "even while you control a session.", mid)
        rto = reply.get("mids", [None])[0] if reply else None
        ledger.record(mid, "in", {"kind": "user"}, text, files, rto, routed="tharos")
        take = self.take_info() if self.take is not None else None
        try:
            ctx = history.context(text, reply, take)
        except Exception:
            log.exception("history context failed")
            ctx = ""
        self.enqueue(text or "(see the attached files)", mid, files, context=ctx)

    # ---- question polls (tharos/asks.py): sessions and jobs ask, you tap
    def on_poll_answer(self, pa: dict) -> None:
        if (pa.get("user") or {}).get("id") != self.owner:
            return
        rec, outcome = asks.record_vote(pa.get("poll_id", ""), pa.get("option_ids") or [])
        if outcome == "answered":
            ledger.record(rec["message_id"], "in", {"kind": "user"}, rec["answer"], routed="answer",
                          extra={"poll_id": rec["poll_id"], "question": rec["question"]})
            self.close_poll(rec)
        elif outcome == "other":
            self.await_text = rec["poll_id"]
            self.say(f"✍️ Type your answer to: <i>{esc(rec['question'])}</i>", rec["message_id"])
        elif outcome == "unknown" and rec is None:
            log.info("vote on an unknown poll %s", pa.get("poll_id"))

    def close_poll(self, rec: dict) -> None:
        """Close an answered poll so the chat shows what was chosen (and it can't be changed)."""
        try:
            self.bot.call("stopPoll", {"chat_id": self.owner, "message_id": rec["message_id"]}, retries=1)
        except TelegramError:
            pass

    # ---- what a reply refers to
    def replied_to(self, msg: dict) -> dict | None:
        """The ledger record of the message this one replies to (or what Telegram quotes of it)."""
        rt = msg.get("reply_to_message")
        if not rt:
            return None
        rec = ledger.lookup(rt["message_id"])
        if rec:
            return rec
        mine = (rt.get("from") or {}).get("id") == self.owner
        return {"mids": [rt["message_id"]], "dir": "in" if mine else "out", "ts": rt.get("date", time.time()),
                "source": {"kind": "user" if mine else "unknown"},
                "text": (rt.get("text") or rt.get("caption") or "")[:1500]}

    def take_info(self) -> dict:
        """The controlled session, with its latest title, for TharOS's context."""
        s = self.take.s
        info = {"pid": s.pid, "sid": s.sid or "", "project": s.project, "cwd": s.cwd,
                "transcript": s.transcript or "", "title": s.title or ""}
        try:
            info["title"] = cs.transcript_summary(s.transcript).get("title") or info["title"]
        except Exception:
            pass
        return info

    def try_pair(self, user: dict, chat: dict, text: str) -> None:
        if chat.get("type") != "private" or not self.pair_code:
            return
        if text.upper().replace("/PAIR", "").strip() == self.pair_code:
            self.owner = int(user["id"])
            set_env_value("OWNER_CHAT_ID", str(self.owner))
            (STATE_DIR / "pairing_code.txt").unlink(missing_ok=True)
            log.info("Paired with user %s (%s)", self.owner, user.get("username"))
            self.say("✅ <b>Paired.</b> This Telegram account is now the only one that can control TharOS.\n\n" + HELP)
        else:
            log.warning("Unpaired message from id=%s ignored", user.get("id"))

    # ---- voice notes
    @staticmethod
    def voice_file(msg: dict, files: list[str]) -> str | None:
        """The saved voice note / round video of this message, if it has one (audio files are not speech)."""
        if not (msg.get("voice") or msg.get("video_note")):
            return None
        return next((f for f in files if f.lower().endswith((".ogg", ".oga", ".opus", ".mp4", ".m4a"))), None)

    def history_worker(self) -> None:
        """Keep the searchable history (tharos/history.py) indexed and the ledger archived."""
        while not self.stop_event.is_set():
            if not history.safe_sync():
                log.warning("history sync failed")
            self.stop_event.wait(600)

    def voice_worker(self) -> None:
        while True:
            item = self.voice_jobs.get()
            try:
                self.handle_voice(*item)
            except Exception as e:
                log.exception("voice note failed")
                self.say(f"💥 Voice note failed: <code>{esc(e)}</code>", item[0])

    _SPOKEN_THAROS = re.compile(r"^\W*(?:hey\s+)?(?:thar\s*-?\s*os|tharos|taros|thar)\b[\s,.:;!?-]*", re.I)

    def handle_voice(self, mid: int, files: list[str], voice: str, caption: str, reply: dict | None,
                     force: str | None = None) -> None:
        self.react(mid, "✍")
        self.typing()
        started = time.time()
        ok, words = st.transcribe(Path(voice))
        others = [f for f in files if f != voice]
        if not ok or not words:
            why = esc(words) if not ok else "no words heard"
            pend = self.state.get("pending_files", []) + files
            self.state.set(pending_files=pend)
            ledger.record(mid, "in", {"kind": "user"}, caption, files,
                          reply.get("mids", [None])[0] if reply else None, routed="pending files")
            return self.say(f"🎤 Couldn't transcribe that voice note ({why}). It's saved on the PC and will be "
                            f"attached to your next message:\n<code>{esc(voice)}</code>", mid)
        log.info("voice note %s transcribed in %.1fs", Path(voice).name, time.time() - started)
        self.say(f"🎤 <i>{esc(words)}</i>", mid, silent=True)
        m = self._SPOKEN_THAROS.match(words)
        if m and words[m.end():].strip():      # "TharOS, what was …": for TharOS, like /thar
            force, words = "tharos", words[m.end():].strip()
        text = f"{caption}\n\n{words}" if caption else words
        if force == "tharos":
            return self.ask_tharos(text, others, mid, reply)
        self.dispatch_text(text, others, mid, reply)

    # ---- attachments
    def collect_files(self, msg: dict, mid: int) -> list[str]:
        items = []
        if msg.get("document"):
            d = msg["document"]
            items.append((d["file_id"], d.get("file_name") or f"document_{mid}"))
        if msg.get("photo"):
            items.append((msg["photo"][-1]["file_id"], f"photo_{mid}.jpg"))
        for kind, ext in (("voice", "ogg"), ("audio", "mp3"), ("video", "mp4"), ("video_note", "mp4")):
            if msg.get(kind):
                items.append((msg[kind]["file_id"], msg[kind].get("file_name") or f"{kind}_{mid}.{ext}"))
        saved = []
        for file_id, name in items:
            try:
                info = self.bot.call("getFile", {"file_id": file_id})
                data = self.bot.download(info["file_path"])
                folder = INBOX_DIR / time.strftime("%Y-%m-%d")
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / safe_filename(name)
                if dest.exists():
                    dest = folder / f"{dest.stem}_{int(time.time())}{dest.suffix}"
                dest.write_bytes(data)
                saved.append(str(dest))
            except (TelegramError, OSError) as e:
                self.say(f"⚠️ Couldn't download <code>{esc(name)}</code>: {esc(e)} (bots can fetch files up to 20 MB)", mid)
        return saved

    # ---- live sessions
    def deliver_live(self, name: str, text: str, files: list[str], mid: int) -> None:
        live.deliver(name, text, files, mid)
        meta = live.get(name)
        if live.is_online(meta):
            self.react(mid, "👀")
        else:
            seen = fmt_duration(time.time() - meta["last_seen"]) + " ago" if meta else "never"
            self.say(f"📥 Queued for live session <b>{esc(name)}</b>. It looks offline (last seen {seen}), "
                     f"so it'll read this when it reconnects. Send /live off to talk to headless Claude instead.", mid)

    # ---- /takeit: drive a running Claude terminal
    STATUS_LABEL = {"working": "⏳ working", "idle": "💤 idle", "waiting": "🔔 needs you", "new": "🆕 no messages yet"}

    def show_live(self, mid: int | None) -> None:
        sessions = cs.list_live_sessions()
        self.state.set(last_live=[{"pid": s.pid, "sid": s.sid} for s in sessions])
        taken = self.take.s.pid if self.take else None
        rows = []
        for i, s in enumerate(sessions, 1):
            mark = " ◀️ <b>controlling</b>" if s.pid == taken else ""
            title = f"\n    <i>{esc(s.title[:70])}</i>" if s.title else ""
            rows.append(f"{i}. <b>{esc(s.project)}</b>{mark}{title}\n    {self.STATUS_LABEL.get(s.status, s.status)} · "
                        f"{esc(s.host)} · {fmt_duration(time.time() - s.last_activity)} ago"
                        + (f" · <code>{s.sid[:8]}</code>" if s.sid else ""))
        legacy = [m for m in live.list_sessions() if live.is_online(m)]
        if not rows and not legacy:
            return self.say("No Claude Code sessions are running on the PC. Open Claude Code in a terminal "
                            "(VS Code, Windows Terminal…), then send /live again.", mid)
        parts, buttons = [], []
        for i, s in enumerate(sessions, 1):     # one tap to take a session (by PID, so the list can't go stale)
            if s.pid == taken:
                buttons.append([(f"🔓 Release {s.project}"[:60], "/release")])
            else:
                buttons.append([(f"🎮 {i}. {s.project}"[:60], f"/takeit pid:{s.pid}")])
        if rows:
            buttons.append([("🔄 Refresh", "/live")])
            parts.append("<b>🖥 Claude sessions running on the PC</b>\n" + "\n".join(rows)
                         + "\n\nTap one to control it from here")
        if legacy:
            parts.append("<b>Monitor-connected</b>: " + ", ".join(esc(m["name"]) for m in legacy)
                         + " (/live &lt;name&gt;)")
        self.say("\n\n".join(parts), mid, buttons=buttons)

    def start_take(self, s: cs.LiveSession, mid: int | None) -> None:
        if self.take and self.take.s.pid == s.pid:
            return self.say(f"🎮 Already controlling <b>{esc(s.project)}</b>. /release to hand it back.", mid)
        t = TakeOver(self, s)
        ok, err = t.probe()
        if not ok:
            return self.say(f"⚠️ Can't type into <b>{esc(s.project)}</b>: {esc(err)}.", mid)
        if self.take:
            self.take.stop()
        self.take = t
        self.state.set(route="take", take={"pid": s.pid, "sid": s.sid, "cwd": s.cwd, "project": s.project})
        t.start()
        last = " ".join((s.last_text or "").split())
        last_html = (f"\n\n<b>Last reply</b>: <i>{esc(last[:400] + ('…' if len(last) > 400 else ''))}</i>"
                     if last else "")
        took_mid = self.say(f"🎮 <b>Took over {esc(s.project)}</b> ({esc(s.host)})"
                 + (f"\n<i>{esc(s.title)}</i>" if s.title else "")
                 + f"\n{self.STATUS_LABEL.get(s.status, s.status)} · last activity "
                   f"{fmt_duration(time.time() - s.last_activity)} ago{last_html}\n\n"
                   "Your messages are now typed into that terminal, and its replies come back here.\n"
                   "<code>/thar msg</code> asks TharOS instead.\n"
                   "/key esc interrupts · /key 1 or /key 2 answers a permission prompt · /release hands it back\n"
                   "Claude commands work too: /compact, /clear… (use //model, //status for names TharOS also has)", mid,
                 buttons=TAKE_BUTTONS)
        self.update_pin(took_mid)
        if s.status == "waiting" and s.notify:
            t.pending_prompt = s.notify
            self.say(f"🔔 It's waiting on: {esc(s.notify.get('message', ''))}\n"
                     "Answer below, or with /key 1 · /key 2 · /key esc", buttons=PROMPT_BUTTONS)

    def update_pin(self, new_mid: int | None = None) -> None:
        """Keep the controlled session pinned at the top of the chat, and nothing pinned without one.
        state.take_pin = {"mid", "pid", "project"} of the pinned message. A stale pin loses its
        buttons too, so an old 🔓 Release can't act on a different session."""
        pin = self.state.get("take_pin") or {}
        want = self.take.s if self.take else None
        if pin and (want is None or pin.get("pid") != want.pid):   # same session: keep its pin
            for method, extra in (("unpinChatMessage", {}),
                                  ("editMessageReplyMarkup", {"reply_markup": {"inline_keyboard": []}})):
                try:
                    self.bot.call(method, dict({"chat_id": self.owner, "message_id": pin["mid"]}, **extra), retries=1)
                except TelegramError:
                    pass
            self.state.set(take_pin=None)
            pin = {}
        if want is not None and not pin and new_mid:
            try:
                self.bot.call("pinChatMessage", {"chat_id": self.owner, "message_id": new_mid,
                                                 "disable_notification": True}, retries=1)
                self.state.set(take_pin={"mid": new_mid, "pid": want.pid, "project": want.project})
            except TelegramError as e:
                log.warning("pin failed: %s", e)

    def restore_take(self) -> None:
        tk = self.state.get("take")
        if self.state.get("route") != "take" or not tk:
            return self.update_pin()           # nothing controlled: no pin left over
        s = next((x for x in cs.list_live_sessions() if x.pid == tk.get("pid")), None)
        if s is None:
            self.state.set(route="claude", take=None)
            self.say(f"⚪ The session you were controlling ({esc(tk.get('project', '?'))}) has closed. "
                     "Messages go to headless Claude again.", silent=True)
            return self.update_pin()
        self.take = TakeOver(self, s)
        self.take.start()
        still = self.say(f"🎮 Still controlling <b>{esc(s.project)}</b>.", silent=True, buttons=TAKE_BUTTONS)
        self.update_pin(still)

    def on_take_ended(self, take: TakeOver, why: str) -> None:
        if self.take is take:
            self.take = None
            self.state.set(route="claude", take=None)
            self.say(f"⚪ <b>{esc(take.s.project)}</b> closed on the PC. Messages go to headless Claude again.",
                     buttons=LIVE_BUTTON)
            self.update_pin()

    def take_message(self, text: str, files: list[str], mid: int) -> None:
        t = self.take
        if t is None or not t.alive():
            if t:
                t.stop()
            self.take = None
            self.state.set(route="claude", take=None)
            self.update_pin()
            return self.say("⚪ The session you were controlling is gone, so this message wasn't sent. "
                            "Messages go to headless Claude again: resend it, or /live.", mid)
        if t.pending_prompt:
            return self.say("🔔 Claude is waiting on a permission prompt, and typing now would press its keys. "
                            "Answer it first: /key 1 (yes) · /key 2 (yes, don't ask again) · /key esc (no).", mid)
        attach = self.state.get("pending_files", []) + files
        if attach:
            text += "\n\n[Files sent from Telegram, saved on this PC:]\n" + "\n".join(f"- {p}" for p in attach)
            self.state.set(pending_files=[])
        if not text.startswith("/"):           # not for Claude Code slash commands (/compact, /model…)
            text += TAKE_BRIEF
        ok, err = t.type_text(text)
        if ok:
            self.react(mid, "👀")
        else:
            self.say(f"⚠️ Couldn't type into <b>{esc(t.s.project)}</b>: {esc(err)}", mid)

    # ---- Claude jobs
    def enqueue(self, prompt: str, mid: int | None, files: list[str], context: str = "",
                kind: str = "job") -> None:
        title, prompt = prompt, context + prompt
        attach = (self.state.get("pending_files", []) if kind == "job" else []) + files
        if attach:
            prompt += "\n\n[Files sent from Telegram, saved on this PC:]\n" + "\n".join(f"- {p}" for p in attach)
            if kind == "job":
                self.state.set(pending_files=[])
        item = {"prompt": prompt, "title": title, "mid": mid, "queued": time.time(), "kind": kind}
        busy = self.current is not None or bool(self.pending)   # a bool: the list itself grows below
        self.pending.append(item)
        self.jobs.put(item)
        if busy:
            self.say(f"🕒 Queued (position {len(self.pending)}). Claude is still busy with another job.", mid,
                     buttons=[[("🛑 Stop current job", "!/stop"), ("🧹 Clear queue", "!/queue clear")]])

    def worker(self) -> None:
        while True:
            item = self.jobs.get()
            if item not in self.pending:      # removed via /queue clear
                continue
            try:
                self.run_job(item)
            except Exception as e:
                log.exception("job crashed")
                self.say(f"💥 Job crashed: <code>{esc(e)}</code>", item["mid"])
            finally:
                if item in self.pending:
                    self.pending.remove(item)
                self.current = None
                self.current_item = None

    def render_progress(self, job: ClaudeJob, headline: str = "⏳ Working") -> str:
        p = job.progress
        lines = [f"{headline} · {fmt_duration(time.time() - p.started)} · {p.steps} steps"]
        if p.last_tool:
            lines.append(f"🔧 {esc(p.last_tool)}")
        live = " ".join(p.live_text.split())
        if live and live != " ".join(p.last_text.split()):
            # Being written right now: show its end, so the progress message reads as it streams in.
            lines.append(f"✍️ <i>{esc(('…' if len(live) > 400 else '') + live[-400:])}</i>")
        elif p.last_text:
            snippet = " ".join(p.last_text.split())
            lines.append(f"💬 <i>{esc(snippet[:220] + ('…' if len(snippet) > 220 else ''))}</i>")
        lines.append(f"📂 {esc(Path(job.cwd).name or job.cwd)} · 🔐 {esc(job.mode)}")
        return "\n".join(lines)

    def run_job(self, item: dict, retry: bool = False) -> None:
        cwd = self.cwd()
        if not os.path.isdir(cwd):
            self.say(f"⚠️ Folder not found: <code>{esc(cwd)}</code>. Use /cd.", item["mid"])
            return
        fresh_note = self._rotate_session()
        sid = self.state.get("session_id")
        resume = bool(sid)
        name = self.state.get("session_name") or ("TharOS · " + " ".join(item.get("title", item["prompt"]).split())[:40])
        if not sid:
            sid = str(uuid.uuid4())
        job = ClaudeJob(self.cfg.claude_bin, item["prompt"], cwd, sid, resume, name,
                        self.mode(), self.model(), self.effort())
        self.current, self.current_item = job, item
        src = {"kind": "job", "sid": sid, "cwd": cwd, "project": Path(cwd).name}
        status_id = self.say(self.render_progress(job, "⏳ Starting") + fresh_note, item["mid"], silent=True, source=src,
                             buttons=JOB_BUTTONS)
        runner = threading.Thread(target=job.run, name="claude-job", daemon=True)
        runner.start()

        def on_timeout():
            job.timed_out = True
            job.kill()
        timer = threading.Timer(self.cfg.job_timeout_min * 60, on_timeout)
        timer.start()
        last_html, last_edit, last_typing = "", 0.0, 0.0
        while runner.is_alive():
            runner.join(timeout=1.0)
            now = time.time()
            if now - last_typing >= 5:
                self.typing()
                last_typing = now
            if now - last_edit >= 4:
                html_now = self.render_progress(job)
                if html_now != last_html:
                    self.edit(status_id, html_now, JOB_BUTTONS)
                    last_html = html_now
                last_edit = now
        timer.cancel()
        p = job.progress
        took = fmt_duration(time.time() - p.started)

        if job.killed:
            why = "⏱ Timed out" if job.timed_out else "🛑 Stopped"
            self.edit(status_id, f"{why} after {took} · {p.steps} steps")
            if p.session_id:
                self._remember(p.session_id, name, cwd, p.context_tokens)
            return
        if p.result is None:
            err = p.error or "unknown error"
            if resume and not retry and "No conversation found" in err:
                self.state.set(session_id=None, session_name=None, session_tokens=0, session_keep=False)
                self.edit(status_id, "♻️ Previous session not found here. Starting a new one…")
                return self.run_job(item, retry=True)
            self.edit(status_id, f"❌ Failed after {took}")
            self.say(f"<b>Claude error</b>\n<pre>{esc(err[-3000:])}</pre>", item["mid"], source=src)
            return

        self._remember(p.session_id or sid, name, cwd, p.context_tokens)
        res = p.result
        ok = not res.get("is_error") and res.get("subtype") == "success"
        meta = f" · {res.get('num_turns', '?')} turns"
        if self.cfg.show_cost and res.get("total_cost_usd") is not None:
            meta += f" · ${res['total_cost_usd']:.2f}"
        self.edit(status_id, f"{'✅ Done' if ok else '⚠️ Ended: ' + esc(res.get('subtype', 'error'))} · {took} · "
                             f"{p.steps} steps{meta}")
        text = (res.get("result") or "").strip() or "(Claude finished without a text reply)"
        src["sid"] = p.session_id or sid
        # While a terminal session is controlled, say this answer is TharOS's own.
        label = "🤖 **TharOS**\n\n" if self.take is not None else ""
        self.say_md(label + text, item["mid"], source=src)
        if len(text) > 12000:
            out = STATE_DIR / "last_result.md"
            out.write_text(text, encoding="utf-8")
            try:
                self.send_doc(out, caption="Full reply as a file", source=src)
            except TelegramError:
                pass
        usage.record(res, time.time() - p.started, p.model, item.get("kind", "job"))
        denials = res.get("permission_denials") or []
        if denials:
            names = sorted({d.get("tool_name", "?") for d in denials})
            self.say("🚫 Some actions were blocked by permission mode <b>" + esc(job.mode) + "</b>: "
                     + esc(", ".join(names)) + "\nIf you trust the task, allow everything and ask again.",
                     buttons=[[("🔓 Allow everything (bypassPermissions)", "!/mode bypassPermissions")]])

    def _remember(self, sid: str, name: str, cwd: str, tokens: int = 0) -> None:
        upd = {"session_id": sid, "session_name": name, "session_used": time.time()}
        if tokens:
            upd["session_tokens"] = tokens
        self.state.set(**upd)
        self.state.remember_session(sid, name, cwd)

    def _rotate_session(self) -> str:
        """Start a fresh session when the current one is big or idle, and say why (else "").

        Resuming makes Claude re-read the whole session before its first step: at 376K tokens a "Hi"
        took 38 s with a cold cache. The [TharOS context] block (recent chat + history search) carries
        the conversation over, so a small session is fast and loses nothing. A session picked with
        /resume is kept as it is."""
        sid = self.state.get("session_id")
        if not sid or self.state.get("session_keep"):
            return ""
        tokens = int(self.state.get("session_tokens", 0) or 0)
        used = self.state.get("session_used") or next(
            (s.get("last_used") for s in self.state.get("sessions", []) if s.get("id") == sid), None)
        idle_min = (time.time() - float(used or 0)) / 60
        why = ""
        if self.cfg.session_max_tokens and tokens >= self.cfg.session_max_tokens:
            why = f"the last one reached {tokens // 1000}K tokens"
        elif self.cfg.session_idle_min and used and idle_min >= self.cfg.session_idle_min:
            why = f"the last one was idle for {fmt_duration(idle_min * 60)}"
        if not why:
            return ""
        log.info("fresh session: %s (was %s)", why, sid)
        self.state.set(session_id=None, session_name=None, session_tokens=0)
        return f"\n🆕 Fresh session ({esc(why)}; /resume brings it back)"

    # =================================================================== commands
    def cmd_start(self, arg, mid, files):
        self.say(HELP, mid, buttons=HELP_BUTTONS)

    cmd_help = cmd_start

    def cmd_pair(self, arg, mid, files):
        self.say("✅ Already paired with this account.", mid)

    def cmd_ping(self, arg, mid, files):
        self.say(f"🏓 pong · TharOS v{__version__} · up {fmt_duration(time.time() - self.started)}", mid)

    def cmd_status(self, arg, mid, files):
        lines = [st.system_status(self.cfg.host_label), ""]
        if self.current:
            lines.append(self.render_progress(self.current, "🤖 Job running"))
        else:
            lines.append("🤖 Claude: idle")
        if len(self.pending) > (1 if self.current else 0):
            lines.append(f"🕒 Queue: {len(self.pending) - (1 if self.current else 0)}")
        sid = self.state.get("session_id")
        lines.append(f"🧵 Session: {esc(self.state.get('session_name') or 'new on next message')}"
                     + (f" <code>{sid[:8]}</code>" if sid else ""))
        lines.append(f"📂 {esc(self.cwd())}")
        lines.append(f"🔐 {esc(self.mode())} · 🧠 {esc(self.model() or 'default')} · effort {esc(self.effort() or 'default')}")
        lines.append(f"🔔 notify {'on' if self.state.get('notify', True) else 'off'} · route {esc(self.state.get('route', 'claude'))}")
        if self.take:
            lines.append(f"🎮 Controlling: <b>{esc(self.take.s.project)}</b> ({esc(self.take.s.host)}) · /release")
        lives = [m for m in live.list_sessions() if live.is_online(m)]
        if lives:
            lines.append("🔗 Live: " + ", ".join(esc(m["name"]) for m in lives))
        self.say("\n".join(lines), mid)

    def cmd_new(self, arg, mid, files):
        self.state.set(session_id=None, session_name=("TharOS · " + arg) if arg else None,
                       session_tokens=0, session_keep=False)
        self.say(f"🆕 Your next message starts a fresh Claude session in <code>{esc(self.cwd())}</code>.", mid)

    def cmd_sessions(self, arg, mid, files):
        items = self.state.get("sessions", [])[:10]
        if not items:
            return self.say("No Telegram sessions yet. Just send a message.", mid)
        cur = self.state.get("session_id")
        self.state.set(last_list=[{"id": s["id"], "cwd": s["cwd"], "name": s["name"]} for s in items])
        rows = [f"{i}. {'▶️ ' if s['id'] == cur else ''}<b>{esc(s['name'])}</b>\n    📂 {esc(Path(s['cwd']).name)} · "
                f"{fmt_duration(time.time() - s['last_used'])} ago" for i, s in enumerate(items, 1)]
        buttons = [[(f"{'▶️' if s['id'] == cur else '↩️'} {i}. {s['name']}"[:60], f"/resume {s['id'][:12]}")]
                   for i, s in enumerate(items, 1)]
        self.say("<b>Telegram sessions</b>\n" + "\n".join(rows) + "\n\nTap one to continue it", mid, buttons=buttons)

    def cmd_recent(self, arg, mid, files):
        items = st.recent_sessions(10)
        if not items:
            return self.say("No Claude sessions found.", mid)
        self.state.set(last_list=[{"id": s["id"], "cwd": s["cwd"], "name": s["title"] or s["id"][:8]} for s in items])
        rows = []
        for i, s in enumerate(items, 1):
            age = time.time() - s["mtime"]
            dot = "🟢" if age < 120 else "⚪"
            rows.append(f"{i}. {dot} <b>{esc((s['title'] or '(untitled)')[:60])}</b>\n    📂 "
                        f"{esc(Path(s['cwd'] or '?').name)} · {fmt_duration(age)} ago · <code>{s['id'][:8]}</code>")
        self.say("<b>Recent Claude sessions on this PC</b>\n" + "\n".join(rows)
                 + "\n\n🟢 = active right now. Resuming an active terminal session from here can conflict; "
                   "use /live for that.\nTap one to continue it headlessly", mid,
                 buttons=[[(f"↩️ {i}. {(s['title'] or s['id'][:8])}"[:60], f"/resume {s['id'][:12]}")]
                          for i, s in enumerate(items, 1)])

    def cmd_resume(self, arg, mid, files):
        if not arg:
            return self.say("Usage: /resume &lt;n&gt; (after /sessions or /recent) or /resume &lt;session-id&gt;", mid)
        target = None
        lst = self.state.get("last_list", [])
        if arg.isdigit() and len(arg) <= 3 and 1 <= int(arg) <= len(lst):   # a list number, not an id
            target = lst[int(arg) - 1]
        else:
            for s in lst + self.state.get("sessions", []):
                if s["id"].startswith(arg):
                    target = s
                    break
            if not target and len(arg) >= 32:
                target = {"id": arg, "cwd": self.cwd(), "name": "resumed " + arg[:8]}
        if not target:
            return self.say("Couldn't find that session. Try /recent first.", mid)
        # Kept as it is: no automatic fresh session until /new, /cd or a session TharOS starts itself.
        upd = {"session_id": target["id"], "session_name": target.get("name") or target["id"][:8],
               "session_keep": True, "session_tokens": 0}
        if target.get("cwd") and os.path.isdir(target["cwd"]):
            upd["cwd"] = target["cwd"]
        self.state.set(**upd)
        self.say(f"▶️ Resumed <b>{esc(upd['session_name'])}</b>\n📂 {esc(self.cwd())}\nYour next message continues it.", mid)

    def cmd_stop(self, arg, mid, files):
        if arg.lower() == "all":
            self.pending = [p for p in self.pending if p is self.current_item]
        if self.current:
            self.current.kill()
            self.say("🛑 Stopping the current job…", mid)
        else:
            self.say("Nothing is running.", mid)

    def cmd_queue(self, arg, mid, files):
        waiting = [p for p in self.pending if p is not self.current_item]
        if arg.lower() == "clear":
            self.pending = [p for p in self.pending if p is self.current_item]
            return self.say(f"🧹 Cleared {len(waiting)} queued prompt(s).", mid)
        if not waiting:
            return self.say("Queue is empty." + (" One job is running." if self.current else ""), mid)
        rows = [f"{i}. {esc(' '.join(p['prompt'].split())[:80])}" for i, p in enumerate(waiting, 1)]
        self.say("<b>Queued</b>\n" + "\n".join(rows), mid, buttons=[[("🧹 Clear queue", "!/queue clear")]])

    def cmd_mode(self, arg, mid, files):
        if not arg:
            cur = self.mode()
            modes = [(("✓ " if m == cur else "") + m, f"!/mode {m}") for m in PERMISSION_MODES]
            return self.say(f"🔐 Permission mode: <b>{esc(cur)}</b>\n"
                            "• auto: Claude's safety classifier approves routine actions (recommended)\n"
                            "• acceptEdits: file edits OK, risky commands blocked\n"
                            "• bypassPermissions: everything allowed (full remote control)", mid,
                            buttons=[modes[i:i + 2] for i in range(0, len(modes), 2)])
        match = next((m for m in PERMISSION_MODES if m.lower() == arg.lower()), None)
        if not match:
            return self.say(f"Unknown mode. Options: {', '.join(PERMISSION_MODES)}", mid)
        self.state.set(mode=match)
        self.say(f"🔐 Permission mode → <b>{match}</b>" + (" ⚠️ Claude can now do anything on the PC." if match == "bypassPermissions" else ""), mid)

    def cmd_model(self, arg, mid, files):
        if not arg:
            cur = self.model()
            opts = [("Sonnet 5.5", "claude-sonnet-5-5"), ("Opus 5.5", "claude-opus-5-5"),
                    ("Haiku 5.5", "claude-haiku-5-5"), ("Fable 5.2", "claude-fable-5-2"), ("Default", "default")]
            row = [(("✓ " if (v == cur or (v == "default" and not cur)) else "") + n, f"!/model {v}") for n, v in opts]
            return self.say(f"🧠 Model for TharOS jobs: <b>{esc(cur or 'default (your Claude Code setting)')}</b>\n"
                            "Tap one, or /model &lt;name&gt;", mid, buttons=[row[:2], row[2:4], row[4:]])
        self.state.set(model=None if arg.lower() == "default" else arg)
        self.say(f"🧠 Model → <b>{esc(self.model() or 'default')}</b>", mid)

    def cmd_effort(self, arg, mid, files):
        if not arg:
            cur = self.effort() or "default"
            row = [(("✓ " if e == cur else "") + e, f"!/effort {e}") for e in ("low", "medium", "high", "xhigh", "max", "default")]
            return self.say(f"Effort for TharOS jobs: <b>{esc(cur)}</b>", mid, buttons=[row[:3], row[3:]])
        if arg.lower() not in ("low", "medium", "high", "xhigh", "max", "default"):
            return self.say("Options: low, medium, high, xhigh, max, default", mid)
        self.state.set(effort=None if arg.lower() == "default" else arg.lower())
        self.say(f"Effort → <b>{esc(self.effort() or 'default')}</b>", mid)

    def cmd_projects(self, arg, mid, files):
        root = Path(self.cfg.projects_root)
        try:
            dirs = sorted([d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")],
                          key=lambda d: d.stat().st_mtime, reverse=True)[:30]
        except OSError as e:
            return self.say(f"Can't read {esc(root)}: {esc(e)}", mid)
        self.state.set(last_projects=[str(d) for d in dirs])
        rows = [f"{i}. {esc(d.name)}" for i, d in enumerate(dirs, 1)]
        btns = [(f"📂 {d.name}"[:40], f"!/cd {i}") for i, d in enumerate(dirs[:12], 1)]
        self.say(f"<b>Projects in {esc(root)}</b> (recent first)\n" + "\n".join(rows)
                 + "\n\nTap one to work there, or /cd &lt;n&gt;", mid,
                 buttons=[btns[i:i + 2] for i in range(0, len(btns), 2)])

    def cmd_cd(self, arg, mid, files):
        if not arg:
            return self.say(f"📂 {esc(self.cwd())}", mid)
        projects = self.state.get("last_projects", [])
        if arg.isdigit() and 1 <= int(arg) <= len(projects):
            target = Path(projects[int(arg) - 1])
        else:
            p = Path(os.path.expandvars(os.path.expanduser(arg.strip('"'))))
            target = p if p.is_absolute() else Path(self.cwd()) / p
        target = target.resolve()
        if not target.is_dir():
            return self.say(f"Not a folder: <code>{esc(target)}</code>", mid)
        self.state.set(cwd=str(target), session_id=None, session_name=None, session_tokens=0, session_keep=False)
        self.say(f"📂 Now in <b>{esc(target)}</b>\n🆕 Next message starts a new Claude session here.", mid)

    def cmd_pwd(self, arg, mid, files):
        self.say(f"📂 <code>{esc(self.cwd())}</code>", mid)

    def cmd_ls(self, arg, mid, files):
        p = Path(arg.strip('"')) if arg else Path(self.cwd())
        if not p.is_absolute():
            p = Path(self.cwd()) / p
        try:
            entries = sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError as e:
            return self.say(f"Can't list: {esc(e)}", mid)
        rows = []
        for e in entries[:80]:
            try:
                rows.append(f"📁 {e.name}/" if e.is_dir() else f"📄 {e.name}  ({e.stat().st_size / 1024:.0f} KB)")
            except OSError:
                continue
        more = f"\n… and {len(entries) - 80} more" if len(entries) > 80 else ""
        self.say(f"<b>{esc(p)}</b>\n<pre>{esc(chr(10).join(rows) or '(empty)')}</pre>{more}", mid)

    def cmd_get(self, arg, mid, files):
        if not arg:
            return self.say("Usage: /get &lt;path&gt;", mid)
        p = Path(arg.strip('"'))
        if not p.is_absolute():
            p = Path(self.cwd()) / p
        if not p.is_file():
            return self.say(f"File not found: <code>{esc(p)}</code>", mid)
        try:
            self.send_doc(p, caption=str(p), reply_to=mid, as_photo=False)
        except TelegramError as e:
            self.say(f"⚠️ {esc(e)}", mid)

    def cmd_sh(self, arg, mid, files):
        if not arg:
            return self.say("Usage: /sh &lt;PowerShell command&gt;  (runs in the current folder, 3 min timeout)", mid)
        self.typing()
        code, out = st.run_shell(arg, self.cwd())
        out = out.strip() or "(no output)"
        head = f"{'✅' if code == 0 else '⚠️ exit ' + str(code)} <code>{esc(arg[:200])}</code>"
        if len(out) > 3500:
            path = STATE_DIR / "last_shell_output.txt"
            path.write_text(out, encoding="utf-8")
            self.say(head + f"\n<pre>{esc(out[-3000:])}</pre>", mid)
            try:
                self.send_doc(path, caption="Full output", as_photo=False)
            except TelegramError:
                pass
        else:
            self.say(head + f"\n<pre>{esc(out)}</pre>", mid)

    def cmd_screenshot(self, arg, mid, files):
        self.typing()
        out = STATE_DIR / "screenshot.jpg"
        out.unlink(missing_ok=True)
        ok, log_out = st.screenshot(out)
        if not ok:
            return self.say(f"⚠️ Screenshot failed (is the PC locked?)\n<pre>{esc(log_out[-1500:])}</pre>", mid)
        try:
            self.send_doc(out, caption="🖥 " + time.strftime("%Y-%m-%d %H:%M:%S"), reply_to=mid)
        except TelegramError as e:
            self.say(f"⚠️ {esc(e)}", mid)

    def cmd_camera(self, arg, mid, files):
        cams = st.list_cameras()
        if not cams:
            return self.say("⚠️ No camera found (or ffmpeg is not installed / not on PATH).", mid)
        a = arg.strip()
        if a.lower() == "list":
            rows = "\n".join(f"{i}. {esc(name)}" for i, (name, _) in enumerate(cams, 1))
            return self.say(f"<b>Cameras</b>\n{rows}\n\nUse <code>/camera &lt;n&gt;</code>", mid)
        if not a:  # default: first real camera, not a virtual one (OBS, phone link, …)
            cam = next((c for c in cams if "virtual" not in c[0].lower()), cams[0])
        elif a.isdigit() and 1 <= int(a) <= len(cams):
            cam = cams[int(a) - 1]
        else:
            cam = next((c for c in cams if a.lower() in c[0].lower()), None)
            if cam is None:
                return self.say(f"No camera matches <code>{esc(a)}</code>. Send /camera list", mid)
        self.typing()
        out = STATE_DIR / "camera.jpg"
        ok, log_out, bright = st.camera_snapshot(out, cam[1])
        if not ok:
            return self.say(f"⚠️ Camera capture failed: {esc(cam[0])}. Is another app using it?\n"
                            f"<pre>{esc(log_out[-1200:])}</pre>", mid)
        caption = f"📷 {cam[0]} · " + time.strftime("%Y-%m-%d %H:%M:%S")
        if bright is not None and bright < 12:
            caption += "\nVery dark: lights off or camera covered?"
        try:
            self.send_doc(out, caption=caption, reply_to=mid)
        except TelegramError as e:
            self.say(f"⚠️ {esc(e)}", mid)

    cmd_cam = cmd_camera

    def cmd_notify(self, arg, mid, files):
        if arg.lower() in ("on", "off"):
            self.state.set(notify=arg.lower() == "on")
        on = self.state.get("notify", True)
        self.say(f"🔔 Claude Code alerts are <b>{'ON' if on else 'OFF'}</b>.\n"
                 f"You get: 🔔 when any Claude session needs you, ✅ when a task longer than "
                 f"{self.cfg.stop_notify_min_seconds}s finishes.\n/notify {'off' if on else 'on'} to change.", mid)

    def cmd_live(self, arg, mid, files):
        if not arg or arg.lower() in ("sessions", "list", "ls", "all"):
            return self.show_live(mid)
        if arg.lower() == "off":
            if self.take:
                return self.cmd_release("", mid, files)
            self.state.set(route="claude")
            return self.say("🔀 Messages now go to headless Claude (TharOS jobs).", mid)
        name = live.safe_name(arg)
        if not live.get(name):
            return self.say(f"No live session called <b>{esc(name)}</b>. Send /live to list them.", mid)
        self.state.set(route=f"live:{name}")
        self.say(f"🔀 Now chatting with live session <b>{esc(name)}</b>. Your messages go straight into that "
                 f"Claude terminal. /live off to switch back.", mid)

    def cmd_takeit(self, arg, mid, files):
        a = arg.strip()
        if a.lower() in ("off", "release", "stop", "done"):
            return self.cmd_release("", mid, files)
        sessions = cs.list_live_sessions()
        if not sessions:
            return self.say("No Claude Code sessions are running on the PC. Open Claude Code in a terminal first.", mid)
        if not a:
            if len(sessions) == 1:
                return self.start_take(sessions[0], mid)
            return self.show_live(mid)             # several: the list has a button for each
        if a.lower().startswith("pid:") and a[4:].isdigit():   # from a /live button
            target = next((s for s in sessions if s.pid == int(a[4:])), None)
            if target is None:
                return self.say("That session has closed.", mid, buttons=[[("🖥 Sessions now", "/live")]])
            return self.start_take(target, mid)
        if a.isdigit():
            lst = self.state.get("last_live", []) or [{"pid": s.pid} for s in sessions]
            n = int(a)
            if not 1 <= n <= len(lst):
                return self.say("No session with that number. Send /live for the list.", mid)
            target = next((s for s in sessions if s.pid == lst[n - 1]["pid"]), None)
            if target is None:
                return self.say("That session has closed. Send /live for a fresh list.", mid)
            return self.start_take(target, mid)
        low = a.lower()
        target = (next((s for s in sessions if s.sid and s.sid.startswith(low)), None)
                  or next((s for s in sessions if low in s.project.lower()), None)
                  or next((s for s in sessions if low in s.title.lower()), None))
        if target is None:
            return self.say(f"No running session matches <code>{esc(a)}</code>. Send /live for the list.", mid)
        self.start_take(target, mid)

    def cmd_release(self, arg, mid, files):
        if not self.take:
            self.state.set(route="claude", take=None)
            self.update_pin()
            return self.say("Not controlling any session.", mid, buttons=LIVE_BUTTON)
        self.release(mid)

    def release(self, mid: int | None = None, why: str = "") -> None:
        name = self.take.s.project
        self.take.stop()
        self.take = None
        self.state.set(route="claude", take=None)
        self.update_pin()
        self.say(f"🔓 {why}{'r' if why else 'R'}eleased <b>{esc(name)}</b>. It keeps running on the PC; your messages go to "
                 "headless Claude jobs again.", mid, buttons=LIVE_BUTTON)

    def cmd_key(self, arg, mid, files):
        if not self.take:
            return self.say("Take a session first.", mid, buttons=LIVE_BUTTON)
        keys = valid_keys(arg.split())
        if not keys:
            return self.say("Usage: /key esc · /key 1 · /key 2 · /key 3 · /key enter · /key up · /key down · "
                            "/key tab · /key shift+tab · /key backspace\nSeveral at once: /key down enter", mid)
        ok, err = self.take.press(keys)
        if ok:
            self.react(mid, "👌")
        else:
            self.say(f"⚠️ Couldn't press keys in <b>{esc(self.take.s.project)}</b>: {esc(err)}", mid)

    def cmd_to(self, arg, mid, files):
        name, _, text = arg.partition(" ")
        if not name or not text.strip():
            return self.say("Usage: /to &lt;live-session&gt; &lt;message&gt;", mid)
        if not live.get(name):
            return self.say(f"No live session called <b>{esc(name)}</b>.", mid)
        self.deliver_live(live.safe_name(name), text.strip(), files, mid)

    # =================================================================== clipboard
    CLIP_DIR = STATE_DIR / "clipboard"

    def cmd_clip(self, arg, mid, files):
        from tharos import clipboard as cb
        a = arg.strip()
        try:
            if files:
                kind, self.clip_own_seq = cb.set_any(files)
                what = "Image" if kind == "image" else f"{len(files)} file{'s' if len(files) > 1 else ''}"
                return self.say(f"📋 {what} copied to the PC clipboard: Ctrl+V pastes "
                                f"{'it' if len(files) == 1 else 'them'}.", mid)
            if a.lower() == "send":
                return self.send_clip_files(mid)
            if a:
                self.clip_own_seq = cb.set_text(a)
                return self.say(f"📋 Copied to the PC clipboard ({len(a)} characters).", mid)
            self.CLIP_DIR.mkdir(parents=True, exist_ok=True)
            self.push_clip(cb.read(self.CLIP_DIR), mid)
        except Exception as e:
            log.exception("clipboard")
            self.say(f"⚠️ Clipboard: {esc(e)}", mid)

    def push_clip(self, got: dict, mid: int | None = None, silent: bool = False) -> None:
        """Send what was read from the PC clipboard to the chat."""
        kind = got.get("kind")
        if kind == "text":
            t = got["text"]
            if len(t) <= 3500:
                self.say(f"📋 <b>PC clipboard</b>\n<pre>{esc(t)}</pre>", mid, silent=silent)
            else:
                out = self.CLIP_DIR / "clipboard.txt"
                out.write_text(t, encoding="utf-8")
                self.send_doc(out, caption=f"📋 PC clipboard ({len(t)} characters)", reply_to=mid, as_photo=False)
        elif kind == "image":
            self.send_doc(got["path"], caption=f"📋 PC clipboard image ({got['size'][0]}×{got['size'][1]})",
                          reply_to=mid, as_photo=True)
        elif kind == "files":
            names = "\n".join(f"• {esc(Path(f).name)}" for f in got["files"][:20])
            more = f"\n… and {len(got['files']) - 20} more" if len(got["files"]) > 20 else ""
            self.say(f"📋 <b>Files on the PC clipboard</b>\n{names}{more}", mid, silent=silent,
                     buttons=[[("📤 Send them here", "!/clip send")]])
        elif mid:
            self.say("📋 The PC clipboard is empty.", mid)

    def send_clip_files(self, mid) -> None:
        from tharos import clipboard as cb
        got = cb.read(self.CLIP_DIR)
        if got.get("kind") != "files":
            return self.say("📋 There are no files on the PC clipboard now.", mid)
        sent = 0
        for f in got["files"][:10]:
            p = Path(f)
            if p.is_dir():
                self.say(f"📁 {esc(p.name)} is a folder: zip it first, or /get a file inside.", mid)
                continue
            try:
                self.send_doc(p, caption=f"📋 {p.name}", as_photo=False)
                sent += 1
            except (TelegramError, OSError) as e:
                self.say(f"⚠️ {esc(p.name)}: {esc(e)}", mid)
        if len(got["files"]) > 10:
            self.say(f"Sent the first 10 of {len(got['files'])} files.", mid)

    def cmd_clipsync(self, arg, mid, files):
        if arg.lower() in ("on", "off"):
            self.state.set(clipsync=arg.lower() == "on")
        on = bool(self.state.get("clipsync", False))
        self.say(f"📋 Clipboard sync is <b>{'ON' if on else 'OFF'}</b>.\n"
                 + ("Everything you copy on the PC (text, images, files) comes here. Copies that password "
                    "managers mark as private are skipped." if on else
                    "Turn it on to get everything you copy on the PC here.")
                 + "\nTo copy to the PC: /clip &lt;text&gt;, a photo or file with caption /clip, or reply /clip.",
                 mid, buttons=[[("Turn off" if on else "Turn on", f"!/clipsync {'off' if on else 'on'}")]])

    def clipsync_worker(self) -> None:
        """While /clipsync is on, send each new PC clipboard copy to the chat (once it settles)."""
        try:
            from tharos import clipboard as cb
        except Exception:
            return
        import hashlib
        last_seq, last_hash = cb.sequence(), None
        while not self.stop_event.wait(1.0):
            try:
                seq = cb.sequence()
                if not self.state.get("clipsync", False) or seq == last_seq:
                    last_seq = seq
                    continue
                time.sleep(0.8)                         # apps write several formats one after another
                if cb.sequence() != seq:
                    continue
                last_seq = seq
                if seq == self.clip_own_seq or cb.is_private():
                    continue
                self.CLIP_DIR.mkdir(parents=True, exist_ok=True)
                for old in self.CLIP_DIR.glob("clipboard_*.png"):
                    if time.time() - old.stat().st_mtime > 86400:
                        old.unlink(missing_ok=True)
                got = cb.read(self.CLIP_DIR)
                if got["kind"] == "image":
                    key = hashlib.sha1(Path(got["path"]).read_bytes()).hexdigest()
                else:
                    key = hashlib.sha1(json.dumps(got, sort_keys=True).encode()).hexdigest()
                if got["kind"] == "empty" or key == last_hash or (got["kind"] == "text" and not got["text"].strip()):
                    continue
                last_hash = key
                self.push_clip(got, silent=True)
            except Exception:
                log.exception("clipsync")
                time.sleep(5)

    # =================================================================== memory
    def cmd_memory(self, arg, mid, files):
        its = sorted(memory.items(), key=lambda i: (i.get("topic", ""), int(i["id"][1:]) if i["id"][1:].isdigit() else 0))
        if not its:
            return self.say("🧠 TharOS doesn't remember anything yet. Say \"remember …\" to it, or "
                            "/remember &lt;fact&gt;.", mid)
        rows, used = [], 0
        for it in its:
            r = f"• <code>{it['id']}</code> " + (f"<i>{esc(it['topic'])}</i>: " if it.get("topic") else "") + esc(it["text"])
            if used + len(r) > 3300:
                rows.append(f"… and {len(its) - len(rows)} more")
                break
            rows.append(r)
            used += len(r)
        btns = [(f"🗑 {it['id']}", f"!/forget {it['id']}") for it in its[:40]]
        self.say(f"🧠 <b>What TharOS remembers</b> ({len(its)})\n" + "\n".join(rows)
                 + "\n\nTap 🗑 to forget one, or tell TharOS what changed.", mid,
                 buttons=[btns[i:i + 4] for i in range(0, len(btns), 4)])

    def cmd_remember(self, arg, mid, files):
        if not arg:
            return self.say("Usage: /remember &lt;a fact&gt;, e.g. /remember my sister's WhatsApp is 'Akki'", mid)
        try:
            it, how = memory.add(arg, by="owner")
        except (memory.MemoryError_, TimeoutError) as e:
            return self.say(f"⚠️ {esc(e)}", mid)
        self.say(("🧠 Remembered " if how == "added" else "🧠 Already known: ") + f"<code>{it['id']}</code> {esc(it['text'])}",
                 mid, buttons=[[("🗑 Undo", f"!/forget {it['id']}")]])

    def cmd_forget(self, arg, mid, files):
        key = arg.strip().lower()
        if key.isdigit():
            key = "m" + key
        if not key:
            return self.cmd_memory("", mid, files)
        try:
            it = memory.delete(key)
        except (memory.MemoryError_, TimeoutError) as e:
            return self.say(f"⚠️ {esc(e)}", mid)
        self.say(f"🧠 Forgot: <s>{esc(it['text'])}</s>", mid)

    # =================================================================== reminders and scheduled tasks
    @staticmethod
    def _split_when(arg: str) -> tuple[str, str] | None:
        """"in 20m drink water" -> ("in 20m", "drink water"); None if it doesn't start with a time.
        Raises ScheduleError when it does, but that time has already passed today."""
        passed = None
        words = arg.split()
        if words and words[0].lower() == "me":
            words = words[1:]
        for n in (4, 3, 2, 1):
            if len(words) <= n:
                continue
            head, rest = " ".join(words[:n]), " ".join(words[n:])
            try:
                schedule.parse_when(head)
            except schedule.ScheduleError as e:
                if "passed" in str(e):
                    passed = passed or e
                continue
            rest = re.sub(r"^(to|that|about)\s+", "", rest, flags=re.I)
            return head, rest
        if passed:
            raise passed
        return None

    def cmd_remind(self, arg, mid, files):
        if not arg:
            return self.say("Usage: /remind 18:30 call mom · /remind in 20m tea · /remind tomorrow 9:00 pay bills\n"
                            "Repeating: just ask TharOS (\"every weekday at 7 remind me to …\").", mid)
        try:
            got = self._split_when(arg)
        except schedule.ScheduleError as e:
            return self.say(f"⚠️ {esc(e)}", mid)
        if got is None:                         # natural language, repeats: let TharOS set it up
            return self.ask_tharos(f"Set this up with the schedule tool: {arg}", files, mid, None)
        try:
            it = schedule.add(got[1], got[0], by="owner")
        except (schedule.ScheduleError, TimeoutError) as e:
            return self.say(f"⚠️ {esc(e)}", mid)
        self.say(f"⏰ Set for <b>{esc(schedule.describe(it))}</b>: {esc(it['text'])}", mid,
                 buttons=[[("❌ Cancel", f"!/unremind {it['id']}")]])

    def cmd_reminders(self, arg, mid, files):
        its = schedule.items()
        if not its:
            return self.say("⏰ Nothing scheduled. /remind 18:30 call mom, or ask TharOS for repeating ones.", mid)
        self.say("<b>⏰ Reminders and scheduled tasks</b>\n" + "\n".join(esc(schedule.line(i)) for i in its[:40]), mid,
                 buttons=[[(f"❌ {i['id']}", f"!/unremind {i['id']}") for i in its[k:k + 4]]
                          for k in range(0, min(len(its), 40), 4)])

    cmd_schedule = cmd_reminders

    def cmd_unremind(self, arg, mid, files):
        key = arg.strip().lower()
        if key.isdigit():
            key = "s" + key
        try:
            it = schedule.delete(key)
        except (schedule.ScheduleError, TimeoutError) as e:
            return self.say(f"⚠️ {esc(e)}", mid)
        self.say(f"❌ Cancelled: <s>{esc(it['text'][:200])}</s>", mid)

    def cmd_snooze(self, arg, mid, files):
        key, _, dur = arg.partition(" ")
        it = self.fired.get(key.strip())
        if it is None:
            return self.say("That reminder is gone (TharOS restarted). Set it again with /remind.", mid)
        try:
            new = schedule.add(it["text"], f"in {dur.strip() or '10m'}", by="owner")
        except schedule.ScheduleError as e:
            return self.say(f"⚠️ {esc(e)}", mid)
        self.say(f"⏰ Snoozed to {esc(schedule.describe(new))}.", mid, silent=True)

    def scheduler_worker(self) -> None:
        while not self.stop_event.is_set():
            try:
                due = schedule.take_due() if self.owner else []
            except Exception:
                log.exception("schedule check failed")
                due = []
            for it, late in due:
                try:
                    self.fire(it, late)
                except Exception:
                    log.exception("firing %s failed", it.get("id"))
            self.stop_event.wait(15)

    def fire(self, it: dict, late: float) -> None:
        note = f" (late by {fmt_duration(late)}: the PC was off or asleep)" if late > 120 else ""
        log.info("schedule fires %s (%s)", it["id"], it["kind"])
        if it["kind"] == "remind":
            self.fired[it["id"]] = it
            self.say(f"⏰ <b>Reminder</b>{note}\n{esc(it['text'])}",
                     buttons=[[("💤 10 min", f"!/snooze {it['id']} 10m"), ("💤 1 hour", f"!/snooze {it['id']} 1h"),
                               ("✅ Done", "!")]])
            return
        m = self.say(f"🤖 <b>Scheduled task</b>{note}: {esc(it['text'][:300])}", silent=True)
        try:
            ctx = history.context(it["text"])
        except Exception:
            ctx = ""
        self.enqueue(f"[Scheduled task {it['id']} ({schedule.describe(it)}), set up earlier by the owner: do it "
                     f"now and reply with the result.]\n{it['text']}", m, [], context=ctx, kind="scheduled")

    # =================================================================== health and usage
    def health_worker(self) -> None:
        h = Health()
        try:
            msg = h.startup_report()
            if msg and self.owner:
                self.say(msg)
        except Exception:
            log.exception("startup report failed")
        while not self.stop_event.wait(60):
            try:
                h.beat()
                if self.owner and self.state.get("alerts", True):
                    for m in h.check():
                        self.say(m)
            except Exception:
                log.exception("health check failed")

    def cmd_alerts(self, arg, mid, files):
        if arg.lower() in ("on", "off"):
            self.state.set(alerts=arg.lower() == "on")
        on = bool(self.state.get("alerts", True))
        self.say(f"🩺 PC health alerts are <b>{'ON' if on else 'OFF'}</b>: disk almost full, memory pressure, "
                 "power cut and back, low battery, and the PC restarting (and whether it shut down unexpectedly).",
                 mid, buttons=[[("Turn off" if on else "Turn on", f"!/alerts {'off' if on else 'on'}")]])

    def cmd_usage(self, arg, mid, files):
        rows = []
        for label, days in (("Today", 0), ("7 days", 7), ("30 days", 30)):
            u = usage.summary(days)
            if not u["jobs"]:
                rows.append(f"<b>{label}</b>: no jobs")
                continue
            rows.append(f"<b>{label}</b>: {u['jobs']} job{'s' if u['jobs'] != 1 else ''}"
                        + (f" ({u['scheduled']} scheduled)" if u["scheduled"] else "")
                        + f" · {fmt_duration(u['secs'])} working · avg {u['avg_secs']:.0f}s"
                        + f"\n    {u['tokens'] / 1e6:.2f}M tokens ({u['out'] / 1e3:.0f}K written) · ${u['cost']:.2f}"
                        + (f" · {u['failed']} failed" if u["failed"] else ""))
        self.say("📈 <b>TharOS usage</b>\n" + "\n".join(rows)
                 + "\n\n<i>$ is the API price of those tokens; on a Claude plan they count toward your plan's "
                   "limits instead.</i>", mid)

    def cmd_restart(self, arg, mid, files):
        self.say("♻️ Restarting TharOS…", mid)
        self.exit_code = EXIT_RESTART
        if self.current:
            self.current.kill()
        self.stop_event.set()

    # ---- local control (tharos/control.py): the tray icon and the settings window
    def control(self, cmd: str) -> dict:
        if cmd == "status":
            return {"role": "bot", "version": __version__, "pid": os.getpid(), "ppid": os.getppid(),
                    "uptime": round(time.time() - self.started), "busy": self.current is not None,
                    "queued": len(self.pending), "take": self.take.s.project if self.take else None,
                    "paired": self.owner is not None}
        if cmd in ("stop", "restart"):
            code = EXIT_SHUTDOWN if cmd == "stop" else EXIT_RESTART
            threading.Thread(target=self.local_exit, args=(code,), daemon=True).start()
            return {"ok": True}
        return {"error": f"unknown command {cmd!r}"}

    def local_exit(self, code: int) -> None:
        """Stop or restart from the PC. The Telegram long poll can take 30 s to return, so if the
        loop hasn't ended a few seconds later the process exits directly (state is already saved)."""
        log.info("local %s requested", "stop" if code == EXIT_SHUTDOWN else "restart")
        self.say("🔴 TharOS stopped from the PC." if code == EXIT_SHUTDOWN else "♻️ Restarting TharOS…", silent=True)
        self.exit_code = code
        if self.current:
            self.current.kill()
        self.stop_event.set()
        time.sleep(4)
        logging.shutdown()
        os._exit(code)

    def cmd_shutdown(self, arg, mid, files):
        if arg.lower() != "confirm":
            return self.say("⚠️ This stops TharOS until the PC is restarted or you start it locally.", mid,
                            buttons=[[("🔴 Shut down", "!/shutdown confirm"), ("Cancel", "!")]])
        self.say("🔴 TharOS shutting down. Bye!", mid)
        self.exit_code = EXIT_SHUTDOWN
        if self.current:
            self.current.kill()
        self.stop_event.set()


# --------------------------------------------------------------------------- entry points

def run_bot() -> int:
    setup_logging("tharos")
    lock = single_instance(LOCK_PORT_BOT)
    if lock is None:
        log.error("Another TharOS bot instance is already running.")
        return EXIT_SHUTDOWN
    cfg = load_config()
    log.info("TharOS v%s starting (claude=%s, owner=%s)", __version__, cfg.claude_bin, cfg.owner_id)
    app = TharOS(cfg)
    control.serve(lock, app.control)
    return app.run()


def supervise() -> int:
    setup_logging("supervisor")
    lock = single_instance(LOCK_PORT_SUPERVISOR)
    if lock is None:
        print("TharOS supervisor is already running.")
        return 0
    stopping, wake = threading.Event(), threading.Event()
    box: dict = {"child": None, "started": time.time()}

    def wait_child(seconds: float) -> None:
        child = box["child"]
        if child is None:
            return
        try:
            child.wait(seconds)
        except subprocess.TimeoutExpired:
            log.warning("bot didn't exit, killing pid=%s", child.pid)
            child.kill()

    def handle(cmd: str) -> dict:
        child = box["child"]
        alive = child is not None and child.poll() is None
        if cmd == "status":
            return {"role": "supervisor", "version": __version__, "pid": os.getpid(),
                    "child": child.pid if alive else None, "uptime": round(time.time() - box["started"])}
        if cmd == "stop":
            stopping.set()
            wake.set()
            if alive and control.request(LOCK_PORT_BOT, "stop") is None:
                child.kill()                   # the bot isn't answering
            threading.Thread(target=wait_child, args=(10,), daemon=True).start()
            return {"ok": True}
        if cmd == "restart":
            wake.set()                         # skip any crash backoff
            if alive and control.request(LOCK_PORT_BOT, "restart") is None:
                child.kill()
            return {"ok": True}
        return {"error": f"unknown command {cmd!r}"}

    control.serve(lock, handle)
    backoff = 5
    while not stopping.is_set():
        started = time.time()
        wake.clear()
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--run"],
                                 cwd=str(ROOT), creationflags=CREATE_NO_WINDOW)
        box["child"] = child
        log.info("bot started pid=%s", child.pid)
        code = child.wait()
        log.info("bot exited code=%s", code)
        if code == EXIT_SHUTDOWN or stopping.is_set():
            return 0
        if code == EXIT_RESTART or wake.is_set():
            backoff = 5
            continue
        backoff = 5 if time.time() - started > 300 else min(backoff * 2, 300)
        wake.wait(backoff)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="TharOS Telegram <-> Claude Code bridge")
    ap.add_argument("--run", action="store_true", help="run the bot directly (no supervisor)")
    args = ap.parse_args()
    return run_bot() if args.run else supervise()


if __name__ == "__main__":
    sys.exit(main())

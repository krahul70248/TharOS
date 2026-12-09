"""/takeit: drive a live Claude Code terminal from Telegram.

Your messages are typed into the session's console (tharos/console_input.py, run as a helper process),
so the desk view stays in sync and the session keeps its full context. A background thread follows the
session's transcript and reports progress (one message, edited in place) and each finished reply.
Permission prompts are not in the transcript; they arrive through the Notification hook registry.
"""
from __future__ import annotations

import base64
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import claude_sessions as cs
from .claude_runner import summarize_tool
from .config import ROOT
from .console_input import KEYS
from .formatting import esc, fmt_duration

log = logging.getLogger("tharos.takeover")
# Under the progress message while the session works (the final edit drops them).
WORKING_BUTTONS = [[("⎋ Interrupt", "/key esc"), ("📸 Screen", "/screenshot")]]
CREATE_NO_WINDOW = 0x08000000


def _norm(text: str) -> str:
    return " ".join(text.split())[:300]


def run_console_helper(pid: int, mode: str, value: str = "", stdin: str | None = None) -> tuple[bool, str]:
    exe = Path(sys.executable)
    py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists() else exe
    try:
        r = subprocess.run([str(py), "-m", "tharos.console_input", str(pid), mode, value], input=stdin,
                           capture_output=True, text=True, timeout=20, cwd=str(ROOT), creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    reasons = {2: "can't attach to its console (closed, or a chat panel without a terminal)",
               3: "couldn't write to its console", 4: "bad key name"}
    return r.returncode == 0, reasons.get(r.returncode, (r.stderr or "").strip()[-300:])


class TakeOver:
    def __init__(self, owner, session: cs.LiveSession):
        self.owner = owner                     # the TharOS bot (say, say_md, edit, on_take_ended)
        self.s = session
        self.follower = cs.TranscriptFollower(session.transcript, session.cwd, since=time.time())
        self.stop_event = threading.Event()
        self.injected: list[str] = []
        self.turn: dict | None = None
        self.last_notify_ts = (session.notify or {}).get("ts", 0)
        self.pending_prompt: dict | None = None   # a permission prompt waiting for /key
        self.thread = threading.Thread(target=self._loop, name="takeover", daemon=True)

    # ---- where messages come from (tharos/ledger.py)
    def source(self) -> dict:
        return {"kind": "take", "pid": self.s.pid, "sid": self.s.sid or "", "project": self.s.project,
                "cwd": self.s.cwd, "transcript": self.s.transcript or ""}

    def _say(self, html_text: str, **kw):
        return self.owner.say(html_text, source=self.source(), **kw)

    # ---- control
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def alive(self) -> bool:
        return cs.is_claude_alive(self.s.pid)

    def probe(self) -> tuple[bool, str]:
        return run_console_helper(self.s.pid, "probe")

    def type_text(self, text: str) -> tuple[bool, str]:
        ok, err = run_console_helper(self.s.pid, "text", "-", stdin=base64.b64encode(text.encode("utf-8")).decode())
        if ok:
            self.injected = (self.injected + [_norm(text)])[-20:]
            if not text.startswith("/"):       # slash commands (/compact, /model…) aren't a Claude turn
                self._start_turn(source="phone")
        return ok, err

    def press(self, keys: list[str]) -> tuple[bool, str]:
        for k in keys:
            ok, err = run_console_helper(self.s.pid, "key", k)
            if not ok:
                return False, err
            time.sleep(0.15)
        self.pending_prompt = None
        return True, ""

    # ---- progress
    def _start_turn(self, source: str) -> None:
        if self.turn:
            return
        self.turn = {"started": time.time(), "steps": 0, "last_tool": "", "last_text": "", "final": [],
                     "status_id": None, "last_html": "", "last_edit": 0.0, "source": source}
        self.turn["status_id"] = self._say(self._render(), silent=True, buttons=WORKING_BUTTONS)

    def _render(self, headline: str = "⏳ Working") -> str:
        t = self.turn or {}
        if t.get("asking") and headline == "⏳ Working":
            headline = "❓ Waiting for your answer (poll below)"
        lines = [f"{headline} · {fmt_duration(time.time() - t.get('started', time.time()))} · {t.get('steps', 0)} steps"]
        if t.get("last_tool"):
            lines.append(f"🔧 {esc(t['last_tool'])}")
        if t.get("last_text"):
            snip = " ".join(t["last_text"].split())
            lines.append(f"💬 <i>{esc(snip[:220] + ('…' if len(snip) > 220 else ''))}</i>")
        lines.append(f"🎮 {esc(self.s.project)} · {esc(self.s.host)}")
        return "\n".join(lines)

    def _finish_turn(self, headline: str, send_reply: bool = True) -> None:
        t = self.turn
        self.pending_prompt = None
        if not t:
            return
        self.turn = None
        took = fmt_duration(time.time() - t["started"])
        self.owner.edit(t["status_id"], f"{headline} · {took} · {t['steps']} steps\n🎮 {esc(self.s.project)}")
        reply = "\n\n".join(x for x in t["final"] if x.strip()).strip()
        if send_reply and reply:
            # Say where it comes from: the reply is the controlled session's, not TharOS's.
            self.owner.say_md(f"🎮 **{self.s.project}**\n\n{reply}", source=self.source())

    # ---- transcript events
    def _handle(self, e: dict) -> None:
        if self.turn and self.turn.get("asking") and e.get("type") in ("user", "assistant"):
            self.turn["asking"] = False        # answered: the tool result (or Claude) moved on
        if self.pending_prompt and e.get("type") in ("user", "assistant"):
            self.pending_prompt = None         # the tool ran or Claude moved on: the prompt was answered
        prompt = cs._prompt_text(e)
        if prompt is not None:
            if prompt.startswith("[Request interrupted"):
                return self._finish_turn("🛑 Interrupted")
            n = _norm(prompt)
            if n in self.injected:
                self.injected.remove(n)
            else:
                snip = " ".join(prompt.split())
                self._say(f"🖥 <b>Typed at the PC</b> ({esc(self.s.project)}):\n<i>"
                               f"{esc(snip[:500] + ('…' if len(snip) > 500 else ''))}</i>", silent=True)
            self._start_turn(source="desk")
            return
        if e.get("type") == "system" and e.get("subtype") == "turn_duration" and not e.get("isSidechain"):
            return self._finish_turn("✅ Done")
        blocks = cs._assistant_blocks(e)
        if not blocks:
            return
        self._start_turn(source="claude")
        t = self.turn
        for b in blocks:
            if b.get("type") == "tool_use":
                t["asking"] = b.get("name") == "AskUserQuestion"    # its polls are on Telegram (tharos/asks.py)
                t["steps"] += 1
                t["last_tool"] = summarize_tool(b.get("name", "?"), b.get("input"))
                t["final"] = []
            elif b.get("type") == "text" and b.get("text", "").strip():
                t["last_text"] = b["text"].strip()
                t["final"].append(b["text"].strip())

    def _check_registry(self) -> None:
        e = cs.registry_for_pid(self.s.pid)
        if not e:
            return
        tr = e.get("transcript")
        if tr and (not self.follower.path or Path(tr) != self.follower.path):
            new_file = not Path(tr).exists() or Path(tr).stat().st_ctime >= time.time() - 120
            self.follower.switch(tr, from_start=new_file)
            if self.s.sid and e.get("session_id") != self.s.sid:
                self._say(f"🔄 {esc(self.s.project)} started a new conversation (/clear or /resume at the PC). "
                               "Following the new one.", silent=True)
            self.s.sid, self.s.transcript = e.get("session_id"), tr
        n = e.get("notify")
        if n and n.get("ts", 0) > self.last_notify_ts:
            self.last_notify_ts = n["ts"]
            msg = n.get("message") or "Claude needs your attention"
            if cs.IDLE_NOTIFICATION in msg.lower():
                return
            self.pending_prompt = n
            tool = f"\n🔧 {esc(self.turn['last_tool'])}" if self.turn and self.turn.get("last_tool") else ""
            self._say(f"🔔 <b>{esc(self.s.project)}</b>: {esc(msg)}{tool}\n\n"
                      "Answer below (or /key 1 · /key 2 · /key esc). 📸 shows the prompt on screen.",
                      buttons=[[("✅ Yes", "!/key 1"), ("✅ Always", "!/key 2"), ("❌ No", "!/key esc")],
                               [("📸 Screen", "/screenshot")]])

    def _loop(self) -> None:
        last_reg = 0.0
        while not self.stop_event.is_set():
            try:
                if not self.alive():
                    if self.turn:
                        self._finish_turn("⚪ Session closed")
                    self.owner.on_take_ended(self, "closed")
                    return
                for entry in self.follower.read_new():
                    self._handle(entry)
                now = time.time()
                if now - last_reg >= 2:
                    self._check_registry()
                    last_reg = now
                t = self.turn
                if t and now - t["last_edit"] >= 4:
                    html = self._render()
                    if html != t["last_html"]:
                        self.owner.edit(t["status_id"], html, WORKING_BUTTONS)
                        t["last_html"] = html
                    t["last_edit"] = now
            except Exception:
                log.exception("takeover loop error")
            self.stop_event.wait(1.0)


def valid_keys(names: list[str]) -> list[str] | None:
    keys = [k.lower() for k in names]
    return keys if keys and all(k in KEYS for k in keys) else None

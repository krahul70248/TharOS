"""The message ledger: what TharOS sent or received, and where it came from.

Every Telegram message in the owner's chat is recorded by message id in state/ledger.jsonl, one JSON
object per line, so a reply to any earlier message can be understood later: what it said, which
files it carried, and its source. Several processes append (the bot, tharos_notify.py run by Claude
sessions and by the hook), so each record is one short line written in a single append.
Nothing is trimmed: tharos/history.py indexes it into state/history.db and moves it to
state/history/ archives when it gets big, so the whole conversation stays searchable.

Record:
  {"ts", "mids": [message ids], "dir": "out" | "in", "source": {...}, "text", "files", "reply_to",
   "routed": "tharos" | "take" | ... (incoming only)}
Source kinds:
  tharos   TharOS itself (menus, status, errors)
  job      a headless TharOS Claude job (sid, cwd)
  take     the terminal session controlled with /takeit (pid, sid, project, cwd)
  session  a Claude session that sent it through tharos_notify.py (pid, sid, project, cwd, transcript)
  hook     a hook alert about a session (event, sid, project, cwd, transcript)
  cli      tharos_notify.py run outside any Claude session
  user     the owner
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .config import STATE_DIR

LEDGER_PATH = STATE_DIR / "ledger.jsonl"
TEXT_MAX = 4000

KIND_LABEL = {"tharos": "TharOS", "job": "TharOS (Claude job)", "take": "controlled session",
              "session": "Claude session", "hook": "session alert", "cli": "command line", "user": "you"}


def _clip(text: str | None, n: int = TEXT_MAX) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def record(mids, direction: str, source: dict | None, text: str = "", files=None,
           reply_to: int | None = None, routed: str | None = None, extra: dict | None = None) -> None:
    """Append one record. `mids` is a message id or a list of them (a long reply split in parts)."""
    ids = [m for m in (mids if isinstance(mids, (list, tuple)) else [mids]) if m]
    if not ids:
        return
    rec = {"ts": round(time.time(), 1), "mids": ids, "dir": direction, "source": source or {"kind": "tharos"},
           "text": _clip(text)}
    if files:
        rec["files"] = [str(f) for f in files]
    if reply_to:
        rec["reply_to"] = reply_to
    if routed:
        rec["routed"] = routed
    if extra:
        rec.update(extra)
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(LEDGER_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def _read(tail_bytes: int = 1_500_000) -> list[dict]:
    try:
        with open(LEDGER_PATH, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def lookup(mid: int) -> dict | None:
    """The record holding message `mid`, newest first; older ones come from the history index."""
    for rec in reversed(_read()):
        if mid in rec.get("mids", []):
            return rec
    try:
        from . import history
        return history.lookup(mid)
    except Exception:
        return None


def recent(n: int = 8) -> list[dict]:
    return _read(300_000)[-n:]


def source_label(src: dict | None) -> str:
    """A short human label: "Claude session NVICON_Web_Pixel_Designer (a1b2c3d4)"."""
    src = src or {}
    label = KIND_LABEL.get(src.get("kind"), src.get("kind") or "?")
    if src.get("project"):
        label += f" {src['project']}"
    if src.get("sid"):
        label += f" ({str(src['sid'])[:8]})"
    if src.get("event"):
        label += f", {src['event']}"
    return label


def describe(rec: dict, now: float | None = None) -> str:
    """Plain-text description of a record, for Claude prompts."""
    now = now or time.time()
    age = int(now - rec.get("ts", now))
    when = f"{age // 60} min ago" if age >= 60 else f"{age}s ago"
    who = "you sent" if rec.get("dir") == "in" else f"sent by {source_label(rec.get('source'))}"
    lines = [f"- {when}, {who}"
             + (f", routed to {rec['routed']}" if rec.get("routed") else "")
             + f": {json.dumps(rec.get('text', ''), ensure_ascii=False)}"]
    if rec.get("files"):
        lines.append("  files: " + ", ".join(rec["files"]))
    src = rec.get("source") or {}
    for key in ("cwd", "transcript"):
        if src.get(key):
            lines.append(f"  source {key}: {src[key]}")
    return "\n".join(lines)


def session_source(kind: str = "session") -> dict | None:
    """Source for the Claude Code session this process runs inside (via its claude.exe ancestor), or None."""
    try:
        from . import claude_sessions as cs
        pid = cs.ancestor_claude_pid()
        if not pid:
            return None
        src = {"kind": kind, "pid": pid}
        reg = cs.registry_for_pid(pid) or {}
        cwd = reg.get("cwd") or ""
        if cwd:
            src["cwd"] = cwd
            src["project"] = Path(cwd).name
        for k_src, k_dst in (("session_id", "sid"), ("transcript", "transcript")):
            if reg.get(k_src):
                src[k_dst] = reg[k_src]
        return src
    except Exception:
        return None

"""Questions to the owner as Telegram polls, answered with one tap.

Used by:
  - hooks/claude_hook.py (PreToolUse on AskUserQuestion): a session you control with /takeit asks
    through Claude Code's own question tool; the poll's answer goes back as the tool's answer.
  - tharos_ask.py: TharOS jobs (claude -p has no question tool) and any script ask from the shell.

ask() sends one poll per question and waits. The asker never reads Telegram itself (the bot is the
only getUpdates poller): it writes state/asks/<poll_id>.json, and the bot fills in "answer" when
your vote (poll_answer) arrives. Every poll ends with "✍️ Other (type it)": pick it and your next
text message becomes the answer. Answered polls are closed, so the chat shows what was chosen.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import ledger
from .config import STATE_DIR, load_config
from .formatting import esc
from .telegram_api import Bot, TelegramError

ASKS_DIR = STATE_DIR / "asks"
OTHER = "✍️ Other (type it)"
MAX_OPTIONS = 10                       # Telegram allows 2-10 poll options
Q_MAX, OPT_MAX = 300, 100


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _path(poll_id: str) -> Path:
    return ASKS_DIR / f"{poll_id}.json"


def read(poll_id: str) -> dict | None:
    try:
        return json.loads(_path(poll_id).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write(rec: dict) -> None:
    ASKS_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(rec["poll_id"])
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def open_asks() -> list[dict]:
    out = []
    for p in ASKS_DIR.glob("*.json") if ASKS_DIR.exists() else []:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if rec.get("answer") is None and not rec.get("closed"):
            out.append(rec)
    return out


def prune(days: float = 7) -> None:
    cutoff = time.time() - days * 86400
    for p in ASKS_DIR.glob("*.json") if ASKS_DIR.exists() else []:
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass


def ask(questions: list[dict], source: dict | None = None, who: str = "", timeout: float = 3600,
        poll_every: float = 1.0) -> dict[str, str] | None:
    """Ask the owner. questions: [{"question", "header"?, "options": [{"label", "description"?}] or
    [str], "multiSelect"?}]. Returns {question: answer} once all are answered (several picks joined
    with ", "), or None on timeout. Raises TelegramError/OSError if a poll can't be sent."""
    cfg = load_config()
    if not cfg.owner_id:
        raise OSError("TharOS is not paired (no OWNER_CHAT_ID)")
    bot = Bot(cfg.token)
    source = source or {"kind": "cli"}
    pending: dict[str, dict] = {}
    for q in questions:
        opts = [(o if isinstance(o, dict) else {"label": str(o)}) for o in q.get("options") or []]
        opts = opts[: MAX_OPTIONS - 1]
        labels = [_clip(o.get("label", "?"), OPT_MAX) for o in opts] + [OTHER]
        notes = [f"<b>{esc(o.get('label', ''))}</b>: {esc(o['description'])}" for o in opts if o.get("description")]
        head = f"❓ <b>{esc(who)}</b> asks" if who else "❓ <b>Question</b>"
        intro = head + (f" · {esc(q['header'])}" if q.get("header") else "")
        if notes:
            intro += "\n" + "\n".join(f"• {n}" for n in notes)
        intro += "\n<i>Tap an answer below, or just type one.</i>"
        intro_msg = bot.call("sendMessage", {"chat_id": cfg.owner_id, "text": intro, "parse_mode": "HTML",
                                             "disable_web_page_preview": True})
        multi = bool(q.get("multiSelect"))
        msg = bot.call("sendPoll", {
            "chat_id": cfg.owner_id, "question": _clip(q.get("question", "?"), Q_MAX),
            "options": [{"text": t} for t in labels], "is_anonymous": False,
            "allows_multiple_answers": multi})
        poll_id = msg["poll"]["id"]
        rec = {"poll_id": poll_id, "message_id": msg["message_id"], "question": q.get("question", "?"),
               "labels": labels, "other": len(labels) - 1, "multi": multi, "who": who, "source": source,
               "asked": time.time(), "answer": None}
        write(rec)
        ledger.record([intro_msg["message_id"], msg["message_id"]], "out", source,
                      f"{q.get('question', '?')}\nOptions: " + " / ".join(labels[:-1]),
                      extra={"poll_id": poll_id})
        pending[poll_id] = rec

    deadline = time.time() + timeout
    answers: dict[str, str] = {}
    while pending and time.time() < deadline:
        time.sleep(poll_every)
        for pid in list(pending):
            rec = read(pid)
            if rec and rec.get("answer") is not None:
                answers[rec["question"]] = rec["answer"]
                del pending[pid]
    for pid, rec in pending.items():           # timed out: close the polls nobody answered
        rec["closed"] = True
        write(rec)
        try:
            bot.call("stopPoll", {"chat_id": cfg.owner_id, "message_id": rec["message_id"]}, retries=1)
        except TelegramError:
            pass
    return None if pending else answers


def record_vote(poll_id: str, option_ids: list[int]) -> tuple[dict | None, str]:
    """Called by the bot for a poll_answer. Returns (ask, outcome): "answered", "other" (wants text),
    "retracted", "unknown"."""
    rec = read(poll_id)
    if not rec or rec.get("closed"):
        return rec, "unknown"
    if not option_ids:
        return rec, "retracted"
    if rec["other"] in option_ids:
        rec["want_text"] = True
        rec["picked"] = [rec["labels"][i] for i in option_ids if 0 <= i < rec["other"]]
        write(rec)
        return rec, "other"
    rec["answer"] = ", ".join(rec["labels"][i] for i in option_ids if 0 <= i < len(rec["labels"]))
    rec["answered"] = time.time()
    write(rec)
    return rec, "answered"


def record_text(rec: dict, text: str) -> None:
    rec["answer"] = ", ".join(rec.get("picked", []) + [text.strip()])
    rec["answered"] = time.time()
    rec.pop("want_text", None)
    write(rec)

"""TharOS's long-term memory: short facts about the owner that every TharOS request starts with.

History (tharos/history.py) answers "what did we say"; memory holds what should simply be known:
who a contact is on WhatsApp, which folder a project lives in, how the owner likes replies. Facts are
added when the owner says "remember …" (or Claude judges a fact durable and useful), changed when
they change, and removed on "forget …" or from /memory.

state/memory.json: {"next": n, "items": [{"id", "text", "topic", "created", "updated", "by"}]}
Several processes write it (the bot, the MCP server of each job), always under a lock.
"""
from __future__ import annotations

import re
import time

from .config import STATE_DIR
from .filelock import locked, read_json, write_json

PATH = STATE_DIR / "memory.json"
LOCK = STATE_DIR / "memory.lock"
MAX_ITEMS = 300
MAX_TEXT = 500
CONTEXT_BUDGET = 3500

# Things that must never be stored, whatever the request: they'd sit in plain text in every prompt.
_SECRET = re.compile(r"(password|passwd|pwd|passcode|\bpin\b|otp|one[- ]time|cvv|api[_ -]?key|secret|token|"
                     r"private key|seed phrase|recovery phrase)\s*(is|=|:)", re.I)


class MemoryError_(Exception):
    pass


def _load() -> dict:
    data = read_json(PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("next", 1)
    data.setdefault("items", [])
    return data


def items() -> list[dict]:
    return _load()["items"]


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", s.lower()).split())


def add(text: str, topic: str = "", by: str = "owner") -> tuple[dict, str]:
    """Save a fact. Returns (item, "added" | "exists"). A near-identical fact isn't added twice."""
    text = " ".join(str(text).split())
    if not text:
        raise MemoryError_("nothing to remember")
    if len(text) > MAX_TEXT:
        raise MemoryError_(f"too long ({len(text)} characters, max {MAX_TEXT}): keep one fact per entry")
    if _SECRET.search(text):
        raise MemoryError_("that looks like a password or secret; TharOS doesn't store those in memory")
    with locked(LOCK):
        data = _load()
        n = _norm(text)
        for it in data["items"]:
            if _norm(it["text"]) == n:
                return it, "exists"
        if len(data["items"]) >= MAX_ITEMS:
            raise MemoryError_(f"memory is full ({MAX_ITEMS} facts); forget some first")
        now = round(time.time())
        it = {"id": f"m{data['next']}", "text": text, "topic": topic.strip().lower()[:30],
              "created": now, "updated": now, "by": by}
        data["next"] += 1
        data["items"].append(it)
        write_json(PATH, data)
        return it, "added"


def update(item_id: str, text: str | None = None, topic: str | None = None) -> dict:
    with locked(LOCK):
        data = _load()
        it = next((i for i in data["items"] if i["id"] == item_id.strip()), None)
        if it is None:
            raise MemoryError_(f"no memory {item_id}")
        if text is not None:
            text = " ".join(text.split())
            if not text or len(text) > MAX_TEXT:
                raise MemoryError_("text must be 1-500 characters")
            if _SECRET.search(text):
                raise MemoryError_("that looks like a password or secret; not stored")
            it["text"] = text
        if topic is not None:
            it["topic"] = topic.strip().lower()[:30]
        it["updated"] = round(time.time())
        write_json(PATH, data)
        return it


def delete(item_id: str) -> dict:
    with locked(LOCK):
        data = _load()
        it = next((i for i in data["items"] if i["id"] == item_id.strip()), None)
        if it is None:
            raise MemoryError_(f"no memory {item_id}")
        data["items"].remove(it)
        write_json(PATH, data)
        return it


def search(query: str, limit: int = 20) -> list[dict]:
    words = _norm(query).split()
    scored = []
    for it in items():
        hay = _norm(it["text"] + " " + it.get("topic", ""))
        score = sum(1 for w in words if w in hay)
        if score:
            scored.append((score, it["updated"], it))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [s[2] for s in scored[:limit]]


def line(it: dict) -> str:
    topic = f"({it['topic']}) " if it.get("topic") else ""
    return f"[{it['id']}] {topic}{it['text']}"


def context_block(budget: int = CONTEXT_BUDGET) -> str:
    """The facts for a prompt, newest first within the budget (all of them while memory is small)."""
    if budget <= 0:
        return ""
    its = sorted(items(), key=lambda i: i["updated"], reverse=True)
    if not its:
        return ""
    out, used = [], 0
    for it in its:
        s = line(it)
        if used + len(s) + bool(out) > budget:
            break
        used += len(s) + bool(out)
        out.append((it.get("topic", ""), int(it["id"][1:]) if it["id"][1:].isdigit() else 0, s))
    more = len(its) - len(out)
    context = "\n".join(x[2] for x in sorted(out))
    if more:
        notice = f"({more} older facts not shown: use the memory tool to search them)"
        suffix = ("\n" if context else "") + notice
        if len(context) + len(suffix) <= budget:
            context += suffix
    return context

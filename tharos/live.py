"""Relay between Telegram and *live* interactive Claude Code sessions.

A live session registers a name and runs `tharos_live.py watch <name>` (e.g. under the
Claude Code Monitor tool). The daemon appends your Telegram messages to
state/live/<name>.inbox.jsonl, and the watcher prints each new one as a line, which
becomes an event inside that Claude session. The session replies with tharos_notify.py --tag <name>.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .config import LIVE_DIR

ONLINE_SECONDS = 90


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip())[:40] or "live"


def meta_path(name: str) -> Path:
    return LIVE_DIR / f"{safe_name(name)}.json"


def inbox_path(name: str) -> Path:
    return LIVE_DIR / f"{safe_name(name)}.inbox.jsonl"


def cursor_path(name: str) -> Path:
    return LIVE_DIR / f"{safe_name(name)}.cursor"


def disabled_path(name: str) -> Path:
    return LIVE_DIR / f"{safe_name(name)}.disabled"


def disable(name: str) -> None:
    """Owner turned this live link off: `watch` refuses to run until the session registers again."""
    unregister(name)
    disabled_path(name).write_text(str(time.time()), encoding="utf-8")


def is_disabled(name: str) -> bool:
    return disabled_path(name).exists()


def register(name: str, desc: str = "", cwd: str = "") -> dict:
    disabled_path(name).unlink(missing_ok=True)       # an explicit register turns the link back on
    meta = {"name": safe_name(name), "desc": desc, "cwd": cwd,
            "registered_at": time.time(), "last_seen": time.time()}
    meta_path(name).write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def heartbeat(name: str) -> None:
    p = meta_path(name)
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        meta = register(name)
    meta["last_seen"] = time.time()
    p.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def unregister(name: str) -> None:
    for p in (meta_path(name), cursor_path(name), inbox_path(name)):
        p.unlink(missing_ok=True)


def get(name: str) -> dict | None:
    try:
        return json.loads(meta_path(name).read_text(encoding="utf-8"))
    except Exception:
        return None


def list_sessions() -> list[dict]:
    items = []
    for p in sorted(LIVE_DIR.glob("*.json")):
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return items


def is_online(meta: dict | None) -> bool:
    return bool(meta) and time.time() - meta.get("last_seen", 0) < ONLINE_SECONDS


def deliver(name: str, text: str, files: list[str] | None = None, msg_id: int | None = None) -> None:
    entry = {"ts": time.time(), "msg_id": msg_id, "text": text, "files": files or []}
    with open(inbox_path(name), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

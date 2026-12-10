"""What TharOS jobs cost: one line per finished job in state/usage.jsonl, summed by /usage."""
from __future__ import annotations

import json
import time

from .config import STATE_DIR

PATH = STATE_DIR / "usage.jsonl"


def record(result: dict, seconds: float, model: str | None, kind: str = "job") -> None:
    u = result.get("usage") or {}
    rec = {"ts": round(time.time()), "kind": kind, "secs": round(seconds, 1),
           "turns": result.get("num_turns") or 0, "cost": round(float(result.get("total_cost_usd") or 0), 4),
           "in": int(u.get("input_tokens") or 0), "out": int(u.get("output_tokens") or 0),
           "cache_read": int(u.get("cache_read_input_tokens") or 0),
           "cache_write": int(u.get("cache_creation_input_tokens") or 0),
           "model": model or "", "ok": not result.get("is_error")}
    try:
        with open(PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _read(since: float) -> list[dict]:
    out = []
    try:
        with open(PATH, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("ts", 0) >= since:
                    out.append(r)
    except OSError:
        pass
    return out


def summary(days: float) -> dict:
    if days < 1:
        lt = time.localtime()
        since = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))   # since midnight
    else:
        since = time.time() - days * 86400
    rows = _read(since)
    s = {"jobs": len(rows), "secs": 0.0, "cost": 0.0, "tokens": 0, "out": 0, "scheduled": 0, "failed": 0}
    for r in rows:
        s["secs"] += r.get("secs", 0)
        s["cost"] += r.get("cost", 0)
        s["tokens"] += r.get("in", 0) + r.get("out", 0) + r.get("cache_read", 0) + r.get("cache_write", 0)
        s["out"] += r.get("out", 0)
        s["scheduled"] += r.get("kind") == "scheduled"
        s["failed"] += not r.get("ok", True)
    s["avg_secs"] = s["secs"] / len(rows) if rows else 0
    return s

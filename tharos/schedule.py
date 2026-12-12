"""Reminders and scheduled TharOS tasks.

A reminder sends a message at its time; a task runs a TharOS job with its text as the prompt
("every morning at 7 send me the weather and my calendar"). The bot checks every 15 s; the MCP
server (Claude's `schedule` tool) and /remind add items. All in state/schedule.json, under a lock.

when:    "in 20m" · "in 2h" · "in 1d" · "18:30" (today, or tomorrow if past) · "tomorrow 9:00" ·
         "2026-12-24 08:00" · "fri 17:00" (next Friday)
repeat:  "" (once) · "daily" · "weekdays" · "weekends" · "mon,thu" · "every 30m" / "every 2h" / "every 1d" ·
         "monthly" (same day each month)
Missed while the PC was off: a reminder still fires (marked late); a repeating item fires once and
moves on to its next time, rather than catching up every missed run.
"""
from __future__ import annotations

import calendar
import re
import time
from datetime import datetime, timedelta

from .config import STATE_DIR
from .filelock import locked, read_json, write_json

PATH = STATE_DIR / "schedule.json"
LOCK = STATE_DIR / "schedule.lock"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DAY_ALIASES = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri",
                "saturday": "sat", "sunday": "sun", "tues": "tue", "thur": "thu", "thurs": "thu"}
MAX_ITEMS = 200


class ScheduleError(Exception):
    pass


def _clock(s: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s.strip().lower())
    if not m:
        raise ScheduleError(f"not a time of day: {s!r} (use 18:30 or 6:30pm)")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap:
        if not 1 <= h <= 12:
            raise ScheduleError(f"bad time {s!r}")
        h = h % 12 + (12 if ap == "pm" else 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ScheduleError(f"bad time {s!r}")
    return h, mi


def _day(s: str) -> str | None:
    s = s.lower().strip()
    s = _DAY_ALIASES.get(s, s)
    return s if s in DAYS else None


def parse_when(when: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    w = " ".join(when.strip().lower().split())
    w = re.sub(r"^(at|on)\s+", "", w)
    if not w:
        raise ScheduleError("no time given")
    m = re.fullmatch(r"in\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)", w)
    if m:
        n, unit = float(m.group(1)), m.group(2)[0]
        secs = n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
        return now + timedelta(seconds=max(1, secs))
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(w.upper() if "T" in w.upper() else w, fmt)
        except ValueError:
            continue
    m = re.fullmatch(r"(today|tomorrow|tmrw|[a-z]+)?\s*(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)", w)
    if m:
        dayword, clock = m.group(1), m.group(2)
        h, mi = _clock(clock)
        base = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        if dayword is None:
            return base if base > now else base + timedelta(days=1)
        if dayword == "today":
            if base <= now:
                raise ScheduleError(f"{clock} today has already passed")
            return base
        if dayword in ("tomorrow", "tmrw"):
            return base + timedelta(days=1)
        d = _day(dayword)
        if d is None:
            raise ScheduleError(f"can't read the time {when!r}")
        ahead = (DAYS.index(d) - now.weekday()) % 7
        cand = base + timedelta(days=ahead)
        return cand if cand > now else cand + timedelta(days=7)
    raise ScheduleError(f"can't read the time {when!r}: use 'in 20m', '18:30', 'tomorrow 9:00', "
                        "'fri 17:00' or '2026-12-24 08:00'")


def normalize_repeat(repeat: str) -> str:
    r = " ".join((repeat or "").strip().lower().split())
    if r in ("", "once", "none", "no"):
        return ""
    if r in ("daily", "every day", "everyday"):
        return "daily"
    if r in ("weekdays", "every weekday"):
        return "weekdays"
    if r in ("weekends", "every weekend"):
        return "weekends"
    if r in ("monthly", "every month"):
        return "monthly"
    if r in ("weekly", "every week"):
        return "weekly"
    m = re.fullmatch(r"every\s+(\d+)\s*(m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)", r)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0]
        secs = n * {"m": 60, "h": 3600, "d": 86400}[unit]
        if secs < 300:
            raise ScheduleError("repeat at most every 5 minutes")
        return f"every {n}{unit}"
    days = [_day(x) for x in re.split(r"[,\s]+", r.replace("every", "")) if x and x != "and"]
    if days and all(days):
        return ",".join(sorted(set(days), key=DAYS.index))
    raise ScheduleError(f"can't read the repeat {repeat!r}: use daily, weekdays, weekends, weekly, monthly, "
                        "'mon,thu' or 'every 2h'")


def _every_seconds(rep: str) -> int:
    n, unit = int(rep[6:-1]), rep[-1]
    return n * {"m": 60, "h": 3600, "d": 86400}[unit]


def next_after(item: dict, after: float) -> float | None:
    """The first run of a repeating item strictly after `after` (epoch seconds)."""
    rep = item.get("repeat") or ""
    if not rep:
        return None
    if rep.startswith("every "):
        step = _every_seconds(rep)
        t = item["next"]
        if t <= after:
            t += step * (int((after - t) // step) + 1)
        return t
    anchor = datetime.fromtimestamp(item["anchor"])
    h, mi = anchor.hour, anchor.minute
    d = datetime.fromtimestamp(after).replace(hour=h, minute=mi, second=anchor.second,
                                                  microsecond=anchor.microsecond)
    if rep == "monthly":
        day = anchor.day
        y, mo = d.year, d.month
        for _ in range(14):
            last = calendar.monthrange(y, mo)[1]
            cand = d.replace(year=y, month=mo, day=min(day, last))
            if cand.timestamp() > after:
                return cand.timestamp()
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
        return None
    if rep == "weekly":
        ok = {anchor.weekday()}
    elif rep == "daily":
        ok = set(range(7))
    elif rep == "weekdays":
        ok = set(range(5))
    elif rep == "weekends":
        ok = {5, 6}
    else:
        ok = {DAYS.index(x) for x in rep.split(",")}
    for i in range(0, 9):
        cand = d + timedelta(days=i)
        if cand.weekday() in ok and cand.timestamp() > after:
            return cand.timestamp()
    return None


def _load() -> dict:
    data = read_json(PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("next", 1)
    data.setdefault("items", [])
    return data


def items() -> list[dict]:
    return sorted(_load()["items"], key=lambda i: i["next"])


def add(text: str, when: str = "", repeat: str = "", kind: str = "remind", by: str = "owner") -> dict:
    text = " ".join(str(text).split()) if kind == "remind" else str(text).strip()
    if not text:
        raise ScheduleError("nothing to remind about" if kind == "remind" else "no task given")
    if kind not in ("remind", "task"):
        raise ScheduleError("kind must be remind or task")
    rep = normalize_repeat(repeat)
    now = datetime.now()
    if when:
        first = parse_when(when, now)
    elif rep and not rep.startswith("every "):
        raise ScheduleError("say what time it repeats at, e.g. when='07:30'")
    elif rep:
        first = now + timedelta(seconds=_every_seconds(rep))
    else:
        raise ScheduleError("say when, e.g. 'in 20m' or '18:30'")
    item = {"kind": kind, "text": text[:4000], "repeat": rep, "created": round(time.time()),
            "anchor": first.timestamp(), "next": first.timestamp(), "by": by, "runs": 0}
    if rep and not rep.startswith("every ") and rep not in ("monthly", "weekly"):
        # "daily" from "tomorrow 7:30" starts tomorrow; "mon,thu at 18:00" starts on the next of those days
        nxt = next_after(item, first.timestamp() - 1)
        if nxt:
            item["next"] = nxt
    with locked(LOCK):
        data = _load()
        if len(data["items"]) >= MAX_ITEMS:
            raise ScheduleError(f"too many scheduled items ({MAX_ITEMS})")
        item["id"] = f"s{data['next']}"
        data["next"] += 1
        data["items"].append(item)
        write_json(PATH, data)
    return item


def delete(item_id: str) -> dict:
    with locked(LOCK):
        data = _load()
        it = next((i for i in data["items"] if i["id"] == item_id.strip()), None)
        if it is None:
            raise ScheduleError(f"no scheduled item {item_id}")
        data["items"].remove(it)
        write_json(PATH, data)
        return it


def take_due(now: float | None = None) -> list[tuple[dict, float]]:
    """Items whose time has come, as (item, how late in seconds). One-off items are removed and
    repeating ones moved to their next time, in the same locked step, so nothing fires twice."""
    now = now or time.time()
    due = []
    with locked(LOCK):
        data = _load()
        changed = False
        for it in list(data["items"]):
            if it["next"] > now:
                continue
            due.append((dict(it), now - it["next"]))
            changed = True
            nxt = next_after(it, now)
            if nxt is None:
                data["items"].remove(it)
            else:
                it["next"] = nxt
                it["runs"] = it.get("runs", 0) + 1
        if changed:
            write_json(PATH, data)
    return due


def describe(it: dict) -> str:
    t = datetime.fromtimestamp(it["next"])
    clock = t.strftime("%H:%M")
    rep = it.get("repeat") or ""
    if not rep:
        today = datetime.now().date()
        if t.date() == today:
            return f"today {clock}"
        if t.date() == today + timedelta(days=1):
            return f"tomorrow {clock}"
        return t.strftime("%a %d %b %H:%M")
    if rep.startswith("every "):
        return f"{rep}, next {t.strftime('%a %H:%M')}"
    if rep == "monthly":
        return f"monthly on day {datetime.fromtimestamp(it['anchor']).day} at {clock}"
    if rep == "weekly":
        return f"weekly on {datetime.fromtimestamp(it['anchor']).strftime('%a')} at {clock}"
    days = {"daily": "daily", "weekdays": "weekdays", "weekends": "weekends"}.get(rep, rep.replace(",", ", "))
    return f"{days} at {clock}"


def line(it: dict) -> str:
    icon = "⏰" if it["kind"] == "remind" else "🤖"
    text = " ".join(it["text"].split())
    return f"{icon} [{it['id']}] {describe(it)}: {text[:120] + ('…' if len(text) > 120 else '')}"

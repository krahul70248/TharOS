"""The whole chat history, kept forever and searchable: what TharOS reads before it answers.

state/ledger.jsonl (tharos/ledger.py) is the append-only write log; several processes add to it.
sync() copies new lines into a SQLite database (state/history.db) with an FTS5 full-text index
(Porter stemming, BM25 ranking). It is incremental (a byte offset), costs milliseconds and needs no
model or extra package. When the ledger passes ROTATE_BYTES it is moved to state/history/ as an
archive, so nothing is ever deleted: old messages stay in the archives and in the index.

context() builds the [TharOS context] block for a TharOS job: the controlled session, the message
being replied to, the recent chat, and the earlier messages that best match the request (with the
messages around them). The job can dig further with tharos_history.py (search / show / recent).
This is keyword search, not embeddings: cheap on this PC. The job does the "semantic" part itself
by reading the hits and running more searches with other words when it needs to.
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path

from .config import STATE_DIR
from .ledger import LEDGER_PATH, KIND_LABEL

DB_PATH = STATE_DIR / "history.db"
ARCHIVE_DIR = STATE_DIR / "history"
ROTATE_BYTES = 2_000_000

# Status/progress lines that carry no conversation: stored, but never returned by search.
_NOISE = ("⏳", "🕒 Queued", "🟢 TharOS online", "♻️", "✅ Done", "❌ Failed")

_STOP = set("""a an and are as at be been but by can could did do does doing done for from get got had has
have he her here hers him his how i if in into is it its just let me my no not now of on or our out please
she so some than that the their them then there these they this those to too up us was we were what when
where which who why will with would yes you your yours ok okay also about any all again thar tharos send
tell show give want need know like make sure""".split())


def _connect() -> sqlite3.Connection:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS msgs(
            id INTEGER PRIMARY KEY, key TEXT UNIQUE, ts REAL, dir TEXT, kind TEXT, project TEXT,
            routed TEXT, noise INTEGER, text TEXT, files TEXT, rec TEXT);
        CREATE TABLE IF NOT EXISTS mids(mid INTEGER PRIMARY KEY, msg INTEGER);
        CREATE INDEX IF NOT EXISTS msgs_ts ON msgs(ts);
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, who, tokenize='porter unicode61');
    """)
    return db


# --------------------------------------------------------------------------- labels

def who(rec: dict) -> str:
    """Who sent it and where it went: "you → session NVICON", "NVICON (controlled session)", "TharOS"."""
    src = rec.get("source") or {}
    if rec.get("dir") == "in":
        routed = rec.get("routed") or ""
        if routed == "take":
            proj = (rec.get("routed_take") or {}).get("project") or "the controlled session"
            return f"you → session {proj}"
        if routed.startswith("live:"):
            return f"you → live session {routed[5:]}"
        return {"tharos": "you → TharOS", "command": "you (command)", "answer": "you (answer to a question)",
                "pending files": "you (files)"}.get(routed, "you")
    kind = src.get("kind")
    proj = src.get("project") or ""
    if kind == "take":
        return f"{proj} (controlled session)"
    if kind == "session":
        return f"{proj} (Claude session)" if proj else "a Claude session"
    if kind == "hook":
        return f"alert about {proj}" if proj else "session alert"
    return KIND_LABEL.get(kind, kind or "?")


def _clip(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def line(rec: dict, n: int = 300, with_date: bool = False) -> str:
    ts = rec.get("ts") or 0
    when = time.strftime("%Y-%m-%d %H:%M" if with_date else "%H:%M", time.localtime(ts))
    mid = (rec.get("mids") or ["?"])[0]
    out = f"- [{when} #{mid}] {who(rec)}: {_clip(rec.get('text', ''), n)}"
    if rec.get("files"):
        out += "  (files: " + ", ".join(rec["files"][:4]) + ")"
    return out


# --------------------------------------------------------------------------- indexing

def _ingest(db: sqlite3.Connection, path: Path, offset: int) -> int:
    """Index complete lines of `path` from `offset`; returns the new offset."""
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            raw = f.read()
    except OSError:
        return offset
    end = raw.rfind(b"\n")
    if end < 0:
        return offset
    for ln in raw[: end + 1].decode("utf-8", "replace").splitlines():
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            continue
        ids = rec.get("mids") or []
        if not ids:
            continue
        text = rec.get("text") or ""
        files = rec.get("files") or []
        src = rec.get("source") or {}
        noise = int(text.lstrip().startswith(_NOISE))
        cur = db.execute(
            "INSERT OR IGNORE INTO msgs(key, ts, dir, kind, project, routed, noise, text, files, rec)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f"{rec.get('dir')}:{ids[0]}", rec.get("ts") or 0, rec.get("dir"), src.get("kind"),
             src.get("project") or (rec.get("routed_take") or {}).get("project"), rec.get("routed"),
             noise, text, json.dumps(files, ensure_ascii=False), json.dumps(rec, ensure_ascii=False)))
        if not cur.rowcount:
            continue
        rowid = cur.lastrowid
        for m in ids:
            db.execute("INSERT OR REPLACE INTO mids(mid, msg) VALUES (?,?)", (m, rowid))
        if not noise:
            db.execute("INSERT INTO fts(rowid, text, who) VALUES (?,?,?)",
                       (rowid, text + ("\n" + " ".join(Path(f).name for f in files) if files else ""), who(rec)))
    return offset + end + 1


def sync() -> None:
    """Bring the index up to date with the ledger, and archive the ledger when it gets big."""
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT v FROM meta WHERE k='offset'").fetchone()
        off = int(row["v"]) if row else 0
        try:
            size = LEDGER_PATH.stat().st_size
        except OSError:
            size = 0
        if off > size:                         # the ledger was replaced behind our back
            off = 0
        off = _ingest(db, LEDGER_PATH, off)
        if size > ROTATE_BYTES:
            ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
            stamp, n = time.strftime("ledger-%Y%m%d-%H%M%S"), 0
            dest = ARCHIVE_DIR / f"{stamp}.jsonl"
            while dest.exists():               # never overwrite an archive
                n += 1
                dest = ARCHIVE_DIR / f"{stamp}-{n}.jsonl"
            try:
                os.replace(LEDGER_PATH, dest)  # fails harmlessly while another process is appending
                _ingest(db, dest, off)         # lines appended since we read
                off = 0
            except OSError:
                pass
        db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('offset', ?)", (str(off),))
        db.execute("COMMIT")
    except sqlite3.Error:
        try:
            db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        db.close()


def safe_sync() -> bool:
    try:
        sync()
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- reading

def _rec(row: sqlite3.Row) -> dict:
    rec = json.loads(row["rec"])
    rec["_id"] = row["id"]
    return rec


def lookup(mid: int) -> dict | None:
    db = _connect()
    try:
        row = db.execute("SELECT m.* FROM mids x JOIN msgs m ON m.id = x.msg WHERE x.mid = ?", (mid,)).fetchone()
        return _rec(row) if row else None
    finally:
        db.close()


def recent(n: int = 12, include_noise: bool = False) -> list[dict]:
    db = _connect()
    try:
        rows = db.execute("SELECT * FROM msgs" + ("" if include_noise else " WHERE noise = 0")
                          + " ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        return [_rec(r) for r in reversed(rows)]
    finally:
        db.close()


def around(mid_or_id: int, before: int = 3, after: int = 3, by_mid: bool = True) -> list[dict]:
    db = _connect()
    try:
        if by_mid:
            row = db.execute("SELECT msg FROM mids WHERE mid = ?", (mid_or_id,)).fetchone()
            if not row:
                return []
            center = row["msg"]
        else:
            center = mid_or_id
        rows = (db.execute("SELECT * FROM msgs WHERE id < ? AND noise = 0 ORDER BY id DESC LIMIT ?",
                           (center, before)).fetchall()[::-1]
                + db.execute("SELECT * FROM msgs WHERE id = ?", (center,)).fetchall()
                + db.execute("SELECT * FROM msgs WHERE id > ? AND noise = 0 ORDER BY id LIMIT ?",
                             (center, after)).fetchall())
        return [_rec(r) for r in rows]
    finally:
        db.close()


def terms(query: str, limit: int = 14) -> list[str]:
    seen: list[str] = []
    for w in re.findall(r"[\w./-]+", query.lower()):
        w = w.strip("./-")
        if len(w) < 3 and not w.isdigit() or w in _STOP or w in seen:
            continue
        seen.append(w)
    return seen[:limit]


def search(query: str, limit: int = 8, project: str | None = None, days: float | None = None,
           exclude: set[int] | None = None) -> list[dict]:
    """Best matches for the words of `query`, BM25 with a mild preference for recent messages."""
    words = terms(query)
    if not words:
        return []
    match = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
    sql = ("SELECT m.*, bm25(fts, 1.0, 0.25) AS score FROM fts JOIN msgs m ON m.id = fts.rowid WHERE fts MATCH ?")
    args: list = [match]
    if project:
        sql += " AND m.project LIKE ?"
        args.append(f"%{project}%")
    if days:
        sql += " AND m.ts >= ?"
        args.append(time.time() - days * 86400)
    sql += " ORDER BY score LIMIT 60"
    db = _connect()
    try:
        rows = db.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        db.close()
    now = time.time()
    ranked = []
    for r in rows:
        if exclude and r["id"] in exclude:
            continue
        age_days = max(0.0, (now - (r["ts"] or now)) / 86400)
        ranked.append((-r["score"] * (1 + 0.5 * math.exp(-age_days / 30)), r))
    ranked.sort(key=lambda x: -x[0])
    return [_rec(r) for _, r in ranked[:limit]]


def stats() -> dict:
    db = _connect()
    try:
        n, first, last = db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM msgs").fetchone()
        return {"messages": n, "first": first, "last": last,
                "archives": len(list(ARCHIVE_DIR.glob("ledger-*.jsonl"))) if ARCHIVE_DIR.exists() else 0}
    finally:
        db.close()


# --------------------------------------------------------------------------- the job's context block

def context(query: str, reply: dict | None = None, take: dict | None = None,
            n_recent: int = 12, n_hits: int = 6, budget: int = 7000) -> str:
    """The [TharOS context] block for a TharOS job. Never raises: on any failure it gets smaller."""
    safe_sync()
    parts = [f"Now: {time.strftime('%Y-%m-%d %H:%M %A')} on the owner's PC."]
    try:
        from . import memory
        facts = memory.context_block()
        parts.append("What you know about the owner (memory; keep it current with the memory tool):\n"
                     + (facts or "(nothing saved yet)"))
    except Exception:
        pass
    if take:
        parts.append(f"The owner is controlling the Claude terminal session {take['project']} "
                     f"(folder {take.get('cwd', '?')}, transcript {take.get('transcript') or '?'})"
                     + (f", titled {take['title']!r}" if take.get("title") else "")
                     + ". Their messages without /thar go to that session; this one was sent to you with /thar.")
    if reply:
        r = dict(reply)
        parts.append("The owner is replying to this message:\n" + line(r, 1200, with_date=True)
                     + "".join(f"\n  source {k}: {(r.get('source') or {})[k]}"
                               for k in ("cwd", "transcript") if (r.get("source") or {}).get(k)))
    shown: set[int] = set()
    try:
        rec_msgs = recent(n_recent)
        shown = {m["_id"] for m in rec_msgs}
        if rec_msgs:
            parts.append("Recent chat (oldest first; you → session X means it was typed into that terminal):\n"
                         + "\n".join(line(m, 280) for m in rec_msgs))
    except Exception:
        pass
    try:
        q = query + (" " + (reply or {}).get("text", "") if reply else "")
        hits = search(q, n_hits, exclude=shown)
        blocks, used = [], 0
        for h in hits:
            if h["_id"] in shown:
                continue
            thread = [m for m in around(h["_id"], 1, 1, by_mid=False) if m["_id"] not in shown]
            shown.update(m["_id"] for m in thread)
            text = "\n".join(line(m, 400 if m["_id"] == h["_id"] else 200, with_date=True) for m in thread)
            if used + len(text) > budget:
                break
            blocks.append(text)
            used += len(text)
        if blocks:
            parts.append("Earlier messages matching this request (keyword search of the full history, "
                         "each with its neighbours):\n" + "\n…\n".join(blocks))
    except Exception:
        pass
    parts.append('More history: python "' + (Path(__file__).resolve().parent.parent / "tharos_history.py").as_posix()
                 + '" search "<words>" | show <#id> | recent 30')
    return "[TharOS context]\n" + "\n\n".join(parts) + "\n[/TharOS context]\n\n"

"""Find the interactive Claude Code sessions running on this PC right now, and follow their transcripts.

Two sources, merged by claude.exe PID:
1. Hooks: hooks/claude_hook.py runs on every Claude Code event and calls record_hook_event(), which writes
   state/claude_sessions/<session_id>.json with the exact claude.exe PID, cwd, transcript path and the
   latest Notification (permission prompts are not in the transcript, so this is the only way to see them).
2. A process scan (psutil): every interactive claude.exe, so sessions opened before the hooks existed show
   up too. Without a hook record, the session is matched to the newest transcript in its folder ("guessed").
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import time
from ctypes import wintypes
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import STATE_DIR

REG_DIR = STATE_DIR / "claude_sessions"
REG_DIR.mkdir(parents=True, exist_ok=True)
PROJECTS_DIR = Path.home() / ".claude" / "projects"

# claude.exe processes that are not an interactive terminal session (headless jobs, SDK/IDE panels, helpers)
NON_INTERACTIVE_FLAGS = {"-p", "--print", "--output-format", "--input-format", "--sdk-url", "--chrome-native-host"}
NON_INTERACTIVE_SUBCOMMANDS = {"mcp", "doctor", "update", "install", "config", "setup-token", "plugin",
                               "migrate-installer", "api-key"}
WORKING_STALE_SECONDS = 15 * 60      # "working" with no transcript writes for this long is shown as idle
IDLE_NOTIFICATION = "waiting for your input"


# --------------------------------------------------------------------------- processes (stdlib only)

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


def process_table() -> dict[int, tuple[int, str]]:
    """{pid: (parent pid, lower-case exe name)} for every process, via a Toolhelp snapshot (fast, no psutil)."""
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    table: dict[int, tuple[int, str]] = {}
    if not snap or snap == wintypes.HANDLE(-1).value:
        return table
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return table


def ancestor_claude_pid(table: dict | None = None, start: int | None = None) -> int | None:
    """The claude.exe that (indirectly) started this process: used by the hook to learn its session's PID."""
    table = table or process_table()
    pid = start or os.getpid()
    for _ in range(12):
        ppid = table.get(pid, (0, ""))[0]
        if not ppid or ppid == pid or ppid not in table:
            return None
        if table[ppid][1] == "claude.exe":
            return ppid
        pid = ppid
    return None


def host_of(pid: int, table: dict) -> str:
    names, cur = [], pid
    for _ in range(8):
        ppid = table.get(cur, (0, ""))[0]
        if not ppid or ppid not in table:
            break
        names.append(table[ppid][1])
        cur = ppid
    for exe, label in (("code.exe", "VS Code"), ("cursor.exe", "Cursor"), ("windsurf.exe", "Windsurf"),
                       ("windowsterminal.exe", "Windows Terminal")):
        if exe in names:
            return label
    if any(n.endswith("64.exe") and n[:-6] in ("idea", "pycharm", "webstorm", "clion", "rider") for n in names):
        return "JetBrains"
    return "terminal"


def is_claude_alive(pid: int | None, table: dict | None = None) -> bool:
    if not pid:
        return False
    table = table or process_table()
    return table.get(pid, (0, ""))[1] == "claude.exe"


# --------------------------------------------------------------------------- hook side

def _reg_path(sid: str) -> Path:
    return REG_DIR / (re.sub(r"[^A-Za-z0-9-]", "_", sid)[:80] + ".json")


def record_hook_event(data: dict) -> dict | None:
    """Called by hooks/claude_hook.py on every event. Returns the session's registry entry."""
    sid = data.get("session_id")
    if not sid:
        return None
    path = _reg_path(sid)
    event = data.get("hook_event_name", "")
    if event == "SessionEnd":
        path.unlink(missing_ok=True)
        return None
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entry = {"session_id": sid, "first_seen": time.time()}
    now = time.time()
    if not entry.get("pid") or event == "SessionStart" or not is_claude_alive(entry.get("pid")):
        entry["pid"] = ancestor_claude_pid()
    entry.update(cwd=data.get("cwd") or entry.get("cwd"),
                 transcript=data.get("transcript_path") or entry.get("transcript"),
                 last_event=event, last_event_ts=now)
    if event == "Notification":
        entry["notify"] = {"ts": now, "message": data.get("message") or "", "type": data.get("notification_type") or ""}
    elif event in ("UserPromptSubmit", "Stop", "SessionStart"):
        entry.pop("notify", None)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(entry, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return entry


def registry() -> list[dict]:
    items = []
    for p in REG_DIR.glob("*.json"):
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return items


def registry_for_pid(pid: int) -> dict | None:
    entries = [e for e in registry() if e.get("pid") == pid]
    return max(entries, key=lambda e: e.get("last_event_ts", 0)) if entries else None


def prune_registry(max_age_days: float = 3) -> None:
    table = process_table()
    for p in REG_DIR.glob("*.json"):
        try:
            e = json.loads(p.read_text(encoding="utf-8"))
            if not is_claude_alive(e.get("pid"), table) and time.time() - e.get("last_event_ts", 0) > max_age_days * 86400:
                p.unlink(missing_ok=True)
        except (OSError, ValueError):
            continue


# --------------------------------------------------------------------------- transcripts

def project_dir(cwd: str) -> Path:
    return PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", cwd)


def _prompt_text(entry: dict) -> str | None:
    """Text of a real user prompt (not tool results, meta, sidechains or slash-command plumbing)."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return None
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        text = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    else:
        return None
    text = text.strip()
    if not text or text.startswith("<"):
        return None
    return text


def _assistant_blocks(entry: dict) -> list[dict]:
    if entry.get("type") != "assistant" or entry.get("isSidechain"):
        return []
    content = (entry.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _read_lines(path: Path, tail_bytes: int | None = None, head_bytes: int | None = None) -> list[dict]:
    try:
        with open(path, "rb") as f:
            if tail_bytes:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - tail_bytes))
                data = f.read()
                data = data[data.find(b"\n") + 1:] if f.tell() > tail_bytes else data
            else:
                data = f.read(head_bytes or -1)
    except OSError:
        return []
    out = []
    for line in data.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def transcript_summary(path: str | Path | None) -> dict:
    """title, status (working/idle), last_text, mtime for a transcript (reads only its tail, plus head if needed)."""
    info = {"title": "", "status": "new", "last_text": "", "mtime": 0.0}
    if not path or not Path(path).exists():
        return info
    p = Path(path)
    info["mtime"] = p.stat().st_mtime
    entries = _read_lines(p, tail_bytes=400_000)
    last_prompt_i, last_end_i = -1, -1
    for i, e in enumerate(entries):
        if e.get("type") in ("ai-title", "custom-title"):
            info["title"] = e.get("customTitle") or e.get("aiTitle") or info["title"]
        elif _prompt_text(e) is not None:
            last_prompt_i = i
        elif e.get("type") == "system" and e.get("subtype") == "turn_duration" and not e.get("isSidechain"):
            last_end_i = i
        for b in _assistant_blocks(e):
            if b.get("type") == "text" and b.get("text", "").strip():
                info["last_text"] = b["text"].strip()
    if last_prompt_i > last_end_i and time.time() - info["mtime"] < WORKING_STALE_SECONDS:
        info["status"] = "working"
    else:
        info["status"] = "idle"
    if not info["title"]:
        for e in _read_lines(p, head_bytes=300_000):
            t = _prompt_text(e)
            if t:
                info["title"] = " ".join(t.split())[:80]
                break
    return info


class TranscriptFollower:
    """Yields new transcript entries as they are appended. Starts at the current end (no history replay)."""

    def __init__(self, path: str | None, cwd: str, since: float):
        self.cwd, self.since, self.buf = cwd, since, b""
        self.path: Path | None = None
        self.pos = 0
        self.switch(path)

    def switch(self, path: str | None, from_start: bool = False) -> None:
        self.path = Path(path) if path else None
        self.buf = b""
        self.pos = 0 if (from_start or not self.path or not self.path.exists()) else self.path.stat().st_size

    def _resolve(self) -> None:
        """No transcript known yet (brand-new session): pick up the first one written after we started following."""
        if self.path and self.path.exists():
            return
        d = project_dir(self.cwd)
        try:
            fresh = [f for f in d.glob("*.jsonl") if f.stat().st_mtime >= self.since - 2]
        except OSError:
            return
        if fresh:
            newest = max(fresh, key=lambda f: f.stat().st_mtime)
            created_after = newest.stat().st_ctime >= self.since - 2
            self.switch(str(newest), from_start=created_after)

    def read_new(self) -> list[dict]:
        self._resolve()
        if not self.path or not self.path.exists():
            return []
        try:
            size = self.path.stat().st_size
            if size < self.pos:              # rewritten/truncated: start over at the end
                self.pos = size
                return []
            if size == self.pos:
                return []
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(size - self.pos)
            self.pos = size
        except OSError:
            return []
        data = self.buf + data
        lines = data.split(b"\n")
        self.buf = lines.pop()               # last piece may be a partial line
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out


# --------------------------------------------------------------------------- discovery (bot side)

@dataclass
class LiveSession:
    pid: int
    cwd: str
    host: str
    started: float
    sid: str | None = None
    transcript: str | None = None
    guessed: bool = False
    title: str = ""
    status: str = "new"          # new | working | idle | waiting
    last_activity: float = 0.0
    last_text: str = ""
    notify: dict | None = None

    @property
    def project(self) -> str:
        return Path(self.cwd).name or self.cwd or f"pid {self.pid}"

    def to_dict(self) -> dict:
        return asdict(self)


def _interactive_processes(table: dict) -> list[dict]:
    try:
        import psutil
    except ImportError:
        return []
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        try:
            if (p.info["name"] or "").lower() != "claude.exe":
                continue
            args = [a.lower() for a in (p.info["cmdline"] or [])[1:]]
            if any(a.split("=")[0] in NON_INTERACTIVE_FLAGS for a in args):
                continue
            if args and args[0] in NON_INTERACTIVE_SUBCOMMANDS:
                continue
            try:
                cwd = p.cwd()
            except Exception:
                cwd = ""
            out.append({"pid": p.info["pid"], "cwd": cwd, "started": p.info["create_time"],
                        "host": host_of(p.info["pid"], table)})
        except Exception:
            continue
    return out


def _guess_transcript(cwd: str, started: float, claimed: set[str]) -> Path | None:
    try:
        files = [f for f in project_dir(cwd).glob("*.jsonl")
                 if f.stem not in claimed and f.stat().st_mtime >= started - 60]
    except OSError:
        return None
    return max(files, key=lambda f: f.stat().st_mtime) if files else None


def list_live_sessions() -> list[LiveSession]:
    table = process_table()
    reg_by_pid: dict[int, dict] = {}
    for e in registry():
        pid = e.get("pid")
        if pid and is_claude_alive(pid, table):
            if pid not in reg_by_pid or e.get("last_event_ts", 0) > reg_by_pid[pid].get("last_event_ts", 0):
                reg_by_pid[pid] = e
    procs = _interactive_processes(table)
    if not procs:                            # no psutil: trust the hook registry alone
        procs = [{"pid": pid, "cwd": e.get("cwd") or "", "started": e.get("first_seen", 0),
                  "host": host_of(pid, table)} for pid, e in reg_by_pid.items()]
    claimed = {e["session_id"] for e in reg_by_pid.values()}
    sessions = []
    for pr in sorted(procs, key=lambda x: x["started"], reverse=True):
        s = LiveSession(pid=pr["pid"], cwd=pr["cwd"], host=pr["host"], started=pr["started"])
        e = reg_by_pid.get(pr["pid"])
        if e:
            s.sid, s.transcript, s.notify = e["session_id"], e.get("transcript"), e.get("notify")
            s.cwd = s.cwd or e.get("cwd") or ""
        elif s.cwd:
            t = _guess_transcript(s.cwd, pr["started"], claimed)
            if t:
                s.sid, s.transcript, s.guessed = t.stem, str(t), True
                claimed.add(t.stem)
        info = transcript_summary(s.transcript)
        s.title, s.status, s.last_text = info["title"], info["status"], info["last_text"]
        s.last_activity = max(info["mtime"], s.started)
        if s.notify and IDLE_NOTIFICATION not in s.notify.get("message", "").lower() \
                and s.notify.get("ts", 0) >= info["mtime"] - 1:
            s.status = "waiting"
        sessions.append(s)
    sessions.sort(key=lambda x: x.last_activity, reverse=True)
    return sessions

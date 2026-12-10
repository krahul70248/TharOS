"""Small persistent JSON state shared by the daemon (writer) and hooks (readers)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from .config import STATE_DIR

STATE_PATH = STATE_DIR / "state.json"

DEFAULTS: dict = {
    "offset": 0,              # Telegram update offset
    "cwd": None,              # working dir for headless Claude jobs
    "session_id": None,       # current headless Claude session
    "session_name": None,
    "session_tokens": 0,      # its size at the last model call (a fresh one starts past SESSION_MAX_TOKENS)
    "session_used": None,     # when a job last ran in it (a fresh one starts after SESSION_IDLE_MIN)
    "session_keep": False,    # picked with /resume: never replaced automatically
    "mode": None,             # permission mode override
    "model": None,
    "effort": None,
    "notify": True,           # hook notifications (Stop / Notification) on/off
    "route": "claude",        # "claude" or "live:<name>"
    "sessions": [],           # recent bot-created sessions
    "pending_files": [],      # files uploaded without caption, attached to next prompt
    "last_list": [],          # ids from the last /sessions or /recent listing
    "last_projects": [],      # paths from the last /projects listing
}


class State:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self.lock = threading.RLock()
        self.data = json.loads(json.dumps(DEFAULTS))
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                pass

    def get(self, key, default=None):
        with self.lock:
            val = self.data.get(key)
            return default if val is None else val

    def set(self, **kwargs) -> None:
        with self.lock:
            self.data.update(kwargs)
            self._save()

    def remember_session(self, sid: str, name: str, cwd: str) -> None:
        with self.lock:
            items = [s for s in self.data.get("sessions", []) if s.get("id") != sid]
            items.insert(0, {"id": sid, "name": name, "cwd": cwd, "last_used": time.time()})
            self.data["sessions"] = items[:25]
            self._save()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        for _ in range(5):
            try:
                tmp.replace(self.path)
                return
            except PermissionError:   # a hook may be reading it on Windows
                time.sleep(0.1)


def read_state_readonly() -> dict:
    try:
        data = json.loads(json.dumps(DEFAULTS))
        data.update(json.loads(STATE_PATH.read_text(encoding="utf-8")))
        return data
    except Exception:
        return json.loads(json.dumps(DEFAULTS))

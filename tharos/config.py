"""Configuration: loads .env (real environment variables win) and fixed paths."""
from __future__ import annotations

import os
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
STATE_DIR = ROOT / "state"
LOG_DIR = ROOT / "logs"
INBOX_DIR = ROOT / "inbox"          # files you send from Telegram land here
LIVE_DIR = STATE_DIR / "live"       # relay for live (interactive) Claude sessions

for _d in (STATE_DIR, LOG_DIR, INBOX_DIR, LIVE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

PERMISSION_MODES = ("auto", "acceptEdits", "bypassPermissions", "manual", "dontAsk", "plan")


def console_python() -> str:
    """python.exe beside the running interpreter. The bot itself runs on pythonw or a renamed copy of
    it (no console streams), but tools that talk over stdin/stdout, like the MCP server, need python.exe."""
    import sys
    exe = Path(sys.executable)
    py = exe.with_name("python.exe")
    return str(py if py.exists() else exe)


MCP_CONFIG = STATE_DIR / "mcp.json"


def write_mcp_config() -> Path:
    """The MCP server every TharOS job loads (tharos_pc.py). alwaysLoad keeps its tools loaded up front
    instead of behind tool search, which would cost a model round trip before the first PC action."""
    import json
    cfg = {"mcpServers": {"tharos": {"type": "stdio", "command": console_python(),
                                     "args": [str(ROOT / "tharos_pc.py")], "alwaysLoad": True}}}
    text = json.dumps(cfg, indent=1)
    if not MCP_CONFIG.exists() or MCP_CONFIG.read_text(encoding="utf-8") != text:
        MCP_CONFIG.write_text(text, encoding="utf-8")
    return MCP_CONFIG


ENV_KEYS = {
    "TELEGRAM_BOT_TOKEN", "OWNER_CHAT_ID", "DEFAULT_CWD", "PROJECTS_ROOT",
    "PERMISSION_MODE", "CLAUDE_MODEL", "CLAUDE_EFFORT", "CLAUDE_BIN",
    "JOB_TIMEOUT_MIN", "SESSION_MAX_TOKENS", "SESSION_IDLE_MIN", "KEEP_AWAKE",
    "STOP_NOTIFY_MIN_SECONDS", "SHOW_COST", "HOST_LABEL", "NOTIFY_IDLE",
    "THAROS_SESSION_BRIEF",
}


def load_env(path: Path = ENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip().strip('"').strip("'")
    for key in ENV_KEYS | values.keys():
        if key in os.environ:
            values[key] = os.environ[key]
    return values


def _find_claude(explicit: str) -> str:
    if explicit:
        return explicit
    for cand in ("claude", "claude.exe", "claude.cmd"):
        found = shutil.which(cand)
        if found:
            return found
    return str(Path.home() / ".local" / "bin" / "claude.exe")


@dataclass
class Config:
    token: str
    owner_id: int | None
    default_cwd: str
    projects_root: str
    permission_mode: str
    model: str
    effort: str
    claude_bin: str
    job_timeout_min: int
    session_max_tokens: int
    session_idle_min: int
    keep_awake: bool
    stop_notify_min_seconds: int
    show_cost: bool
    host_label: str


def load_config() -> Config:
    env = load_env()
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing in .env")
    owner = env.get("OWNER_CHAT_ID", "").strip()
    return Config(
        token=token,
        owner_id=int(owner) if owner.lstrip("-").isdigit() else None,
        # Empty = the TharOS folder, worked out at start, so it follows the folder if it moves.
        default_cwd=env.get("DEFAULT_CWD") or ROOT.as_posix(),
        projects_root=env.get("PROJECTS_ROOT") or ROOT.as_posix(),
        permission_mode=env.get("PERMISSION_MODE", "auto"),
        model=env.get("CLAUDE_MODEL", ""),
        effort=env.get("CLAUDE_EFFORT", ""),
        claude_bin=_find_claude(env.get("CLAUDE_BIN", "")),
        job_timeout_min=int(env.get("JOB_TIMEOUT_MIN", "120")),
        # A TharOS session is replaced by a fresh one past this size or idle time (0 = never).
        # The [TharOS context] block carries the conversation over, so small sessions lose nothing.
        session_max_tokens=int(env.get("SESSION_MAX_TOKENS", "80000")),
        session_idle_min=int(env.get("SESSION_IDLE_MIN", "120")),
        keep_awake=env.get("KEEP_AWAKE", "1") == "1",
        stop_notify_min_seconds=int(env.get("STOP_NOTIFY_MIN_SECONDS", "60")),
        show_cost=env.get("SHOW_COST", "0") == "1",
        host_label=env.get("HOST_LABEL", socket.gethostname()),
    )

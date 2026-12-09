"""Desktop side of TharOS: start/stop/status, Start with Windows, and .env editing.

Shared by the tray icon (tharos_tray.pyw) and the settings window (tharos_settings.pyw).
Only the standard library; nothing here runs inside the bot itself.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import winreg
from pathlib import Path

from . import __version__
from .config import ENV_PATH, LOG_DIR, ROOT, INBOX_DIR
from .control import LOCK_PORT_BOT, LOCK_PORT_SUPERVISOR, port_taken, request

APP_NAME = "TharOS"
APP_ID = "TharOS.Desktop"                    # AppUserModelID: own taskbar icon/grouping for the windows
ICON = ROOT / "assets" / "tharos.ico"
TRAY_ON, TRAY_OFF = ROOT / "assets" / "tray_on.ico", ROOT / "assets" / "tray_off.ico"
BOT_SCRIPT = ROOT / "tharos_bot.py"
TRAY_SCRIPT = ROOT / "tharos_tray.pyw"
SETTINGS_SCRIPT = ROOT / "tharos_settings.pyw"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DETACHED = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
CREATE_NO_WINDOW = 0x08000000


def pythonw() -> str:
    exe = Path(sys.executable)
    cand = Path(sys.base_prefix) / "pythonw.exe"
    return str(cand if cand.exists() else exe)


def launcher(kind: str) -> str:
    """TharOS's own copy of pythonw.exe (scripts/make_exe.py), so Task Manager says "TharOS" or
    "TharOS Bot" instead of "Python". Falls back to pythonw.exe if it hasn't been built."""
    exe = Path(sys.base_prefix) / ("TharOS Bot.exe" if kind == "bot" else "TharOS.exe")
    return str(exe) if exe.exists() else pythonw()


# --------------------------------------------------------------------------- running TharOS

def status() -> dict:
    """{"state": "running" | "starting" | "stopped" | "legacy", ...bot status fields}.
    legacy = a TharOS from before the control channel holds the ports: running, but only killable."""
    bot = request(LOCK_PORT_BOT, "status", 0.8)
    if bot and not bot.get("error"):
        return dict(bot, state="running")
    sup = request(LOCK_PORT_SUPERVISOR, "status", 0.8)
    if sup and not sup.get("error"):
        return dict(sup, state="starting")
    if port_taken(LOCK_PORT_BOT) or port_taken(LOCK_PORT_SUPERVISOR):
        return {"state": "legacy"}
    return {"state": "stopped"}


def start() -> None:
    if status()["state"] != "stopped":
        return
    subprocess.Popen([launcher("bot"), str(BOT_SCRIPT)], cwd=str(ROOT), creationflags=DETACHED, close_fds=True)


def _kill_legacy() -> None:
    """Kill tharos_bot.py processes the old way (no control channel): command-line match."""
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'tharos_bot\\.py' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=CREATE_NO_WINDOW,
                   capture_output=True, timeout=30)


def stop(wait: float = 15) -> bool:
    """Stop the supervisor and the bot. True once both are gone."""
    if request(LOCK_PORT_SUPERVISOR, "stop") is None and request(LOCK_PORT_BOT, "stop") is None:
        if status()["state"] == "stopped":
            return True
        _kill_legacy()
    deadline = time.time() + wait
    while time.time() < deadline:
        if not port_taken(LOCK_PORT_BOT) and not port_taken(LOCK_PORT_SUPERVISOR):
            return True
        time.sleep(0.4)
    _kill_legacy()
    return not port_taken(LOCK_PORT_BOT)


def restart() -> None:
    st = status()["state"]
    if st in ("running", "starting") and request(LOCK_PORT_SUPERVISOR, "restart") is not None:
        return
    stop()
    start()


# --------------------------------------------------------------------------- Start with Windows

def tray_command(*args: str) -> str:
    return " ".join([f'"{launcher("tray")}"', f'"{TRAY_SCRIPT}"', *args])


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, tray_command("--autostart"))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# --------------------------------------------------------------------------- shell helpers

def open_path(path: Path | str) -> None:
    os.startfile(str(path))


def open_settings() -> None:
    subprocess.Popen([launcher("tray"), str(SETTINGS_SCRIPT)], cwd=str(ROOT), creationflags=DETACHED, close_fds=True)


def set_app_id() -> None:
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


# --------------------------------------------------------------------------- .env

def read_env() -> dict[str, str]:
    """The values in .env as written (no environment overrides, unlike config.load_env)."""
    out: dict[str, str] = {}
    if ENV_PATH.exists():
        for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def write_env(values: dict[str, str]) -> None:
    """Update keys in place, keeping comments and order; new keys go at the end.
    A missing .env starts from .env.example."""
    if ENV_PATH.exists():
        text = ENV_PATH.read_text(encoding="utf-8")
    else:
        example = ROOT / ".env.example"
        text = example.read_text(encoding="utf-8") if example.exists() else ""
    for key, val in values.items():
        val = val.replace("\n", " ").strip()
        pat = re.compile(rf"^{re.escape(key)}=.*$", re.M)
        if pat.search(text):
            text = pat.sub(lambda _m: f"{key}={val}", text, count=1)
        else:
            text = text.rstrip("\n") + f"\n{key}={val}\n"
    tmp = ENV_PATH.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, ENV_PATH)


__all__ = ["APP_NAME", "ICON", "LOG_DIR", "INBOX_DIR", "ROOT", "__version__"]

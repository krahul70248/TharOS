#!/usr/bin/env python
"""Connect a *live* (interactive) Claude Code session to Telegram via TharOS.

  python tharos_live.py register <name> [--desc "what this session does"]
  python -u tharos_live.py watch <name>      # prints one line per incoming Telegram message (use with Monitor)
  python tharos_live.py reply <name> "text"  # same as tharos_notify.py --tag <name>
  python tharos_live.py list | unregister <name>

Inside Claude Code: register, then start a Monitor running `python -u tharos_live.py watch <name>`
(re-arm when it expires; unread messages are kept). On Telegram: /live <name> routes your messages here.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import live  # noqa: E402


def fmt_entry(name: str, entry: dict) -> str:
    text = " ⏎ ".join(str(entry.get("text", "")).splitlines())
    files = entry.get("files") or []
    extra = f" [files: {', '.join(files)}]" if files else ""
    when = time.strftime("%H:%M:%S", time.localtime(entry.get("ts", time.time())))
    return f"TELEGRAM→{name} {when}: {text}{extra}"


def watch(name: str, poll: float = 1.0) -> int:
    # Monitor/console stdout may default to cp1252 on Windows; message text and "→" need UTF-8
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    name = live.safe_name(name)
    if live.is_disabled(name):
        print(f"TharOS live link '{name}' was turned off by the owner (they asked to stop this monitoring). "
              "Do not re-arm this Monitor. The owner can still reach this session with /takeit.", flush=True)
        return 0
    if not live.get(name):
        live.register(name, cwd=os.getcwd())
    inbox, cur_file = live.inbox_path(name), live.cursor_path(name)
    cursor = int(cur_file.read_text() or 0) if cur_file.exists() else 0
    print(f"TharOS live link '{name}' is listening (send /live {name} in Telegram)", flush=True)
    last_hb = 0.0
    while True:
        now = time.time()
        if now - last_hb >= 10:
            if live.is_disabled(name):
                print(f"TharOS live link '{name}' was turned off by the owner (they asked to stop this monitoring). "
              "Do not re-arm this Monitor. The owner can still reach this session with /takeit.", flush=True)
                return 0
            live.heartbeat(name)
            last_hb = now
        if inbox.exists() and inbox.stat().st_size > cursor:
            with open(inbox, "rb") as f:
                f.seek(cursor)
                chunk = f.read()
            end = chunk.rfind(b"\n")
            if end >= 0:
                for raw in chunk[: end + 1].splitlines():
                    try:
                        print(fmt_entry(name, json.loads(raw.decode("utf-8"))), flush=True)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                cursor += end + 1
                cur_file.write_text(str(cursor))
        time.sleep(poll)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register")
    r.add_argument("name")
    r.add_argument("--desc", default="")
    w = sub.add_parser("watch")
    w.add_argument("name")
    rp = sub.add_parser("reply")
    rp.add_argument("name")
    rp.add_argument("text", nargs="+")
    u = sub.add_parser("unregister")
    u.add_argument("name")
    d = sub.add_parser("disable", help="turn a live link off: watch refuses to run until 'register' again")
    d.add_argument("name")
    sub.add_parser("list")
    a = ap.parse_args()

    if a.cmd == "register":
        meta = live.register(a.name, a.desc, os.getcwd())
        print(f"registered live session '{meta['name']}'")
    elif a.cmd == "watch":
        return watch(a.name)
    elif a.cmd == "reply":
        import subprocess
        return subprocess.call([sys.executable, str(ROOT / "tharos_notify.py"), "--tag", a.name, " ".join(a.text)])
    elif a.cmd == "disable":
        live.disable(a.name)
        print(f"live link '{a.name}' turned off")
    elif a.cmd == "unregister":
        live.unregister(a.name)
        print(f"unregistered '{a.name}'")
    elif a.cmd == "list":
        for m in live.list_sessions():
            state = "online" if live.is_online(m) else "offline"
            print(f"{m['name']:20} {state:8} {m.get('desc', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

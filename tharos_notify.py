#!/usr/bin/env python
"""Send a message or file to your TharOS Telegram chat. Works whether or not the daemon is running.

Examples:
  python tharos_notify.py "Build finished ✅ — 42 tests passed"
  python tharos_notify.py --tag research "Report is ready"
  python tharos_notify.py --file D:/out/report.pdf --caption "Final PDF"
  python tharos_notify.py --tag nvicon --screenshot --caption "Current screen"
  echo "long text" | python tharos_notify.py --stdin
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import ledger  # noqa: E402
from tharos.config import load_config  # noqa: E402
from tharos.messaging import send_file, send_markdown  # noqa: E402
from tharos.telegram_api import Bot, TelegramError  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Send a message/file to the TharOS owner on Telegram")
    ap.add_argument("text", nargs="*", help="message text (Markdown)")
    ap.add_argument("--file", action="append", default=[], help="file to send (repeatable)")
    ap.add_argument("--caption", help="caption for files")
    ap.add_argument("--tag", help="prefix the message with a session tag, e.g. research")
    ap.add_argument("--stdin", action="store_true", help="read the message from stdin")
    ap.add_argument("--text-file", help="read the message from a file")
    ap.add_argument("--delete-after", action="store_true", help="delete --text-file after sending")
    ap.add_argument("--silent", action="store_true", help="deliver without a notification sound")
    ap.add_argument("--screenshot", action="store_true", help="capture the whole screen and send it")
    ap.add_argument("--source", help="JSON source for the message ledger (set by the hook); "
                                     "default: the Claude session this runs in, detected from its claude.exe")
    a = ap.parse_args()
    try:
        source = json.loads(a.source) if a.source else None
    except json.JSONDecodeError:
        source = None
    if source is None:
        source = ledger.session_source() or {"kind": "cli"}
    # Say where it comes from: a session's own sends are tagged with its project unless it chose a tag.
    if not a.tag and source.get("kind") == "session" and source.get("project"):
        a.tag = source["project"]

    cfg = load_config()
    if not cfg.owner_id:
        print("TharOS is not paired yet (OWNER_CHAT_ID missing in .env).", file=sys.stderr)
        return 2
    bot = Bot(cfg.token)

    text = " ".join(a.text)
    if a.stdin:
        text = (text + "\n" if text else "") + sys.stdin.buffer.read().decode("utf-8", "replace")
    if a.text_file:
        p = Path(a.text_file)
        text = (text + "\n" if text else "") + p.read_text(encoding="utf-8", errors="replace")
        if a.delete_after:
            p.unlink(missing_ok=True)
    text = text.strip()
    if a.tag and text:
        text = f"**[{a.tag}]** {text}"

    if a.screenshot:
        import tempfile
        import time
        from tharos.system_tools import screenshot
        shot = Path(tempfile.gettempdir()) / f"tharos_screen_{int(time.time())}.jpg"
        ok, out = screenshot(shot)
        if not ok:
            print(f"screenshot failed: {out}", file=sys.stderr)
            return 1
        a.file.insert(0, str(shot))
        if not a.caption:
            a.caption = "Screenshot"

    try:
        if text:
            ids = send_markdown(bot, cfg.owner_id, text, silent=a.silent)
            ledger.record(ids, "out", source, text)
        for f in a.file:
            cap = a.caption or Path(f).name
            if a.tag:
                cap = f"[{a.tag}] {cap}"
            mid = send_file(bot, cfg.owner_id, f, caption=cap)
            shown = "[screen capture]" if a.screenshot and f == str(shot) else f
            ledger.record(mid, "out", source, cap, files=[shown])
    except (TelegramError, OSError) as e:
        print(f"send failed: {e}", file=sys.stderr)
        return 1
    finally:
        if a.screenshot:
            shot.unlink(missing_ok=True)
    if not text and not a.file:
        print("nothing to send", file=sys.stderr)
        return 2
    print("sent")
    return 0


if __name__ == "__main__":
    sys.exit(main())

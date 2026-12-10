#!/usr/bin/env python
"""Search the whole TharOS chat history (every message, both ways, kept forever).

TharOS jobs use it when the [TharOS context] block in their prompt isn't enough.

Examples:
  python tharos_history.py search "screenshot login page"
  python tharos_history.py search "deploy" --project my-app --days 14 --limit 20
  python tharos_history.py show 4821 --around 5     (a message id from search/recent, with its neighbours)
  python tharos_history.py recent 30
  python tharos_history.py stats
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import history  # noqa: E402


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Search the TharOS chat history")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="keyword search (BM25, stemmed; any of the words)")
    s.add_argument("query", nargs="+")
    s.add_argument("--project", help="only messages from/to this project (substring)")
    s.add_argument("--days", type=float, help="only the last N days")
    s.add_argument("--limit", type=int, default=12)
    s.add_argument("--full", action="store_true", help="don't shorten message text")
    sh = sub.add_parser("show", help="one message with the messages around it")
    sh.add_argument("mid", type=lambda v: int(v.lstrip("#")))
    sh.add_argument("--around", type=int, default=4)
    r = sub.add_parser("recent", help="the latest messages")
    r.add_argument("n", nargs="?", type=int, default=20)
    sub.add_parser("stats", help="how much history there is")
    a = ap.parse_args()

    history.safe_sync()
    if a.cmd == "search":
        hits = history.search(" ".join(a.query), a.limit, a.project, a.days)
        if not hits:
            print("No matches. Try other words, a project name, or fewer filters.")
        for h in hits:
            print(history.line(h, 100_000 if a.full else 500, with_date=True))
        if hits:
            print("\nshow <#id> --around N gives the conversation around a hit.")
    elif a.cmd == "show":
        msgs = history.around(a.mid, a.around, a.around)
        if not msgs:
            print(f"No message #{a.mid}.")
        for m in msgs:
            mark = ">>" if a.mid in (m.get("mids") or []) else "  "
            print(mark + history.line(m, 100_000, with_date=True))
            src = m.get("source") or {}
            for k in ("cwd", "transcript"):
                if mark == ">>" and src.get(k):
                    print(f"     source {k}: {src[k]}")
    elif a.cmd == "recent":
        for m in history.recent(a.n):
            print(history.line(m, 500, with_date=True))
    else:
        st = history.stats()
        fmt = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "-"  # noqa: E731
        print(f"{st['messages']} messages, {fmt(st['first'])} to {fmt(st['last'])}, {st['archives']} archived ledger files")
    return 0


if __name__ == "__main__":
    sys.exit(main())

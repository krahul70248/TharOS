#!/usr/bin/env python
"""Ask the owner a question on Telegram as a poll, wait for the answer, print it.

For TharOS jobs (headless claude -p has no question tool) and any script on this PC. The owner
taps an option, or types an answer. Prints the answer on stdout (exit 0); prints NO_ANSWER and
exits 3 if nobody answers in time.

  python tharos_ask.py "Deploy to production now?" -o "Yes, deploy" -o "No, wait"
  python tharos_ask.py "Which parts?" -o API -o UI -o Docs --multi --header Scope --timeout 20
  Options can carry a description: -o "Fast::skips the tests"  (label::description)
From Claude Code's Bash tool, give the call a long timeout (e.g. 3600000 ms): it waits for the owner.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import asks, ledger  # noqa: E402


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Ask the TharOS owner a question as a Telegram poll")
    ap.add_argument("question")
    ap.add_argument("-o", "--option", action="append", default=[], help='an answer option (2-9); "label::description"')
    ap.add_argument("--multi", action="store_true", help="allow several answers")
    ap.add_argument("--header", help="short topic shown above the poll")
    ap.add_argument("--timeout", type=float, default=50, help="minutes to wait (default 50)")
    ap.add_argument("--who", help="who is asking (default: TharOS for jobs, else the session's project)")
    a = ap.parse_args()
    if len(a.option) < 2:
        print("Give at least two options (-o ... -o ...). For an open question, offer the likely answers: "
              "the owner can always type their own.", file=sys.stderr)
        return 2
    options = []
    for o in a.option:
        label, _, desc = o.partition("::")
        options.append({"label": label.strip(), "description": desc.strip()} if desc else {"label": label.strip()})
    if os.environ.get("THAROS_JOB") == "1":
        source, who = {"kind": "job"}, a.who or "TharOS"
    else:
        source = ledger.session_source() or {"kind": "cli"}
        who = a.who or source.get("project") or "TharOS"
    q = {"question": a.question, "options": options, "multiSelect": a.multi}
    if a.header:
        q["header"] = a.header
    try:
        answers = asks.ask([q], source, who=who, timeout=a.timeout * 60)
    except Exception as e:
        print(f"Couldn't ask on Telegram: {e}", file=sys.stderr)
        return 1
    if answers is None:
        print(f"NO_ANSWER: the owner didn't answer within {a.timeout:g} minutes")
        return 3
    print(next(iter(answers.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())

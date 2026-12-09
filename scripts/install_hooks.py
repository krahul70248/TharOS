"""Register (or remove) TharOS's Claude Code hooks in ~/.claude/settings.json.

Idempotent: an event that already runs hooks/claude_hook.py is left alone, other hooks and settings
are never touched, and a backup (settings.json.tharos-bak) is written before any change.
  python scripts/install_hooks.py            add the missing hooks
  python scripts/install_hooks.py --remove   remove TharOS's hooks
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = Path.home() / ".claude" / "settings.json"
EVENTS = ("SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd", "PreToolUse")
# PreToolUse only for Claude Code's question tool: a /takeit session's questions go to Telegram as polls,
# and the hook waits for your tap (up to 55 min), hence the long timeout.
SPECIAL = {"PreToolUse": {"matcher": "AskUserQuestion", "timeout": 3600}}
COMMAND = f"python {(ROOT / 'hooks' / 'claude_hook.py').as_posix()}"


def ours(hook: dict) -> bool:
    return "claude_hook.py" in str(hook.get("command", "")) and "tharos" in str(hook.get("command", "")).lower()


def main() -> int:
    remove = "--remove" in sys.argv
    data = {}
    if SETTINGS.exists():
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as e:
            print(f"! {SETTINGS} is not valid JSON ({e}); hooks not changed.")
            return 1
    hooks = data.setdefault("hooks", {})
    changed = []
    for ev in EVENTS:
        groups = hooks.get(ev, [])
        present = any(ours(h) for g in groups for h in g.get("hooks", []))
        if remove and present:
            for g in groups:
                g["hooks"] = [h for h in g.get("hooks", []) if not ours(h)]
            hooks[ev] = [g for g in groups if g.get("hooks")]
            if not hooks[ev]:
                del hooks[ev]
            changed.append(ev)
        elif not remove and not present:
            spec = SPECIAL.get(ev, {})
            group = {"hooks": [{"type": "command", "command": COMMAND, "timeout": spec.get("timeout", 10)}]}
            if spec.get("matcher"):
                group = {"matcher": spec["matcher"], **group}
            groups.append(group)
            hooks[ev] = groups
            changed.append(ev)
    if not hooks:
        data.pop("hooks", None)
    if not changed:
        print("Claude Code hooks: already " + ("removed" if remove else "installed"))
        return 0
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, SETTINGS.with_name("settings.json.tharos-bak"))
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(SETTINGS)
    print(("Removed" if remove else "Added") + " Claude Code hooks: " + ", ".join(changed))
    return 0


if __name__ == "__main__":
    sys.exit(main())

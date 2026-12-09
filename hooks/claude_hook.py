#!/usr/bin/env python
"""Claude Code hook -> TharOS Telegram alerts.

Registered in ~/.claude/settings.json for SessionStart, UserPromptSubmit, Notification, Stop and SessionEnd.
- Every event: records the session (claude.exe PID, cwd, transcript, latest Notification) in
  state/claude_sessions/, which is how /live finds running terminals and /takeit sees permission prompts.
- Notification: Claude needs your permission/input -> 🔔 alert (while /notify is on). The generic idle reminder
  "Claude is waiting for your input" is skipped unless NOTIFY_IDLE=1 in .env.
- Stop: a turn finished -> ✅ alert with Claude's last message, only if the turn took longer than
  STOP_NOTIFY_MIN_SECONDS (default 60s), so quick back-and-forth at the desk doesn't spam you.
- No alerts for a session you are driving with /takeit (the bot streams it already).
- SessionStart: prints the TharOS brief (BRIEF), which Claude Code adds to the session's context, so
  every session on this PC knows it is part of TharOS: "send it" / a screenshot goes to the owner's
  Telegram through tharos_notify.py. THAROS_SESSION_BRIEF=0 in .env turns it off.
Jobs started by TharOS itself (THAROS_JOB=1) get the brief but no alerts, since the bot reports those.
- PreToolUse on AskUserQuestion (registered with matcher "AskUserQuestion" and a long timeout): in
  the session you control with /takeit, each question goes to Telegram as a poll (tharos/asks.py) and
  your tap comes back as the tool's answer, so nothing waits in the terminal. Other sessions get the
  normal question UI. This is the one place the hook waits, and only for that session.
Alerts carry their source (--source) so the message ledger knows which session they are about.
Otherwise the hook prints nothing: stdout of SessionStart/UserPromptSubmit hooks goes into Claude's context.
The hook never blocks Claude: it hands the message to a detached sender process and exits at once.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP = 0x00000008, 0x00000200


def _ts(entry: dict) -> float | None:
    try:
        return datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, AttributeError):
        return None


def parse_transcript(path: str | None) -> tuple[str, float | None]:
    """Return (last assistant text, seconds since the last real user prompt)."""
    if not path or not os.path.exists(path):
        return "", None
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 600_000))
        lines = f.read().decode("utf-8", "replace").splitlines()
    last_text, turn_start = "", None
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = e.get("message") or {}
        content = msg.get("content")
        if e.get("type") == "assistant" and not last_text and isinstance(content, list):
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            if any(t.strip() for t in texts):
                last_text = "\n".join(t for t in texts if t.strip())
        if e.get("type") == "user" and not e.get("isMeta") and not e.get("isSidechain"):
            is_prompt = isinstance(content, str) or (
                isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in content)
                and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))
            if is_prompt:
                turn_start = _ts(e)
                break
    return last_text, (time.time() - turn_start) if turn_start else None


def fmt(seconds: float) -> str:
    s = int(seconds)
    return f"{s}s" if s < 60 else (f"{s // 60}m {s % 60:02d}s" if s < 3600 else f"{s // 3600}h {s % 3600 // 60:02d}m")


def dispatch(text: str, source: dict | None = None) -> None:
    tmp = Path(tempfile.gettempdir()) / f"tharos_{uuid.uuid4().hex}.md"
    tmp.write_text(text, encoding="utf-8")
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else sys.executable)
    extra = ["--source", json.dumps(source)] if source else []
    subprocess.Popen([exe, str(ROOT / "tharos_notify.py"), "--text-file", str(tmp), "--delete-after", *extra],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, close_fds=True)


BRIEF = """TharOS is active on this PC: the owner's Telegram <-> Claude Code bridge ({root}).
This session is part of it. The owner may be away from the desk, and TharOS can drive this session
from Telegram (/takeit), so a prompt may come from their phone.

- When the owner asks to send, share or show something ("send it", "send ss", a screenshot, a file,
  a report, a result), deliver it to their Telegram chat. Do not answer with a link or a local path:
    python {notify} --tag {tag} --file <path> --caption "<what it is>"   (repeat --file for more)
    python {notify} --tag {tag} "<short message>"
- A screenshot of the PC's screen: python {notify} --tag {tag} --screenshot
  A screenshot of something you are building (an app, a page): capture it yourself (e.g. a headless
  browser), then send the image with --file, one short caption per image.
- Files the owner sends from Telegram land in {inbox}\\<date>\\. Voice notes (.ogg) are their
  instructions: transcribe with python {transcribe} <file> and act on the text.
- It reaches only the owner's own chat. Never read or print {root}\\.env (bot token, owner id).
- Run these from PowerShell on this PC (Git Bash may not find python)."""


def session_brief(data: dict) -> str | None:
    """The TharOS brief for this session, or None when it is turned off."""
    try:
        from tharos.config import load_env
        if load_env().get("THAROS_SESSION_BRIEF", "1").strip() == "0":
            return None
    except Exception:
        pass
    cwd = data.get("cwd") or ""
    tag = "".join(c if c.isalnum() or c in "-_" else "-" for c in (Path(cwd).name or "claude"))[:32].lower()
    return BRIEF.format(root=ROOT, notify=ROOT / "tharos_notify.py", transcribe=ROOT / "tharos_transcribe.py",
                        inbox=ROOT / "inbox", tag=tag or "claude")


ASK_TIMEOUT = 55 * 60                         # under the hook's 3600 s timeout in settings.json


def ask_on_telegram(data: dict) -> int:
    """PreToolUse AskUserQuestion: answer it from Telegram when this session is under /takeit."""
    if data.get("tool_name") != "AskUserQuestion":
        return 0
    from tharos.state import read_state_readonly
    state = read_state_readonly()
    take = state.get("take") or {}
    if state.get("route") != "take" or not take:
        return 0                               # at the desk: the normal question UI
    mine = bool(take.get("sid")) and take.get("sid") == data.get("session_id")
    if not mine and take.get("pid"):
        from tharos.claude_sessions import ancestor_claude_pid
        mine = ancestor_claude_pid() == take.get("pid")
    if not mine:
        return 0
    from tharos import asks
    tool_input = data.get("tool_input") or {}
    cwd = data.get("cwd") or take.get("cwd") or ""
    project = Path(cwd).name or take.get("project") or "Claude"
    source = {"kind": "take", "pid": take.get("pid"), "sid": data.get("session_id") or "", "project": project,
              "cwd": cwd, "transcript": data.get("transcript_path") or ""}
    try:
        answers = asks.ask(tool_input.get("questions") or [], source, who=project, timeout=ASK_TIMEOUT)
    except Exception:
        return 0                               # Telegram unreachable: fall back to the terminal UI
    if answers is None:
        out = {"permissionDecision": "deny",
               "permissionDecisionReason": "The owner is away and gets questions on Telegram, but didn't answer "
                                           f"within {ASK_TIMEOUT // 60} minutes. Continue with your best judgement "
                                           "if it's safe, or stop and explain what you need."}
    else:
        out = {"permissionDecision": "allow", "permissionDecisionReason": "answered on Telegram (TharOS)",
               "updatedInput": dict(tool_input, answers=answers)}
    print(json.dumps({"hookSpecificOutput": dict({"hookEventName": "PreToolUse"}, **out)}))
    sys.stdout.flush()
    return 0


def main() -> int:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError:
        return 0
    if data.get("hook_event_name") == "PreToolUse":
        return ask_on_telegram(data)
    if data.get("hook_event_name") == "SessionStart":
        brief = session_brief(data)
        if brief:                              # added to Claude's context (new, resumed and compacted sessions)
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": brief}}))
            sys.stdout.flush()
    if os.environ.get("THAROS_JOB") == "1":
        return 0
    entry = None
    try:                                       # register the session for /live and /takeit (never fatal)
        from tharos.claude_sessions import record_hook_event
        entry = record_hook_event(data)
    except Exception:
        pass
    if data.get("hook_event_name") not in ("Notification", "Stop"):
        return 0
    from tharos.config import load_env
    from tharos.state import read_state_readonly
    state = read_state_readonly()
    if not state.get("notify", True):
        return 0
    take = state.get("take") or {}
    if state.get("route") == "take" and entry and take.get("pid") and entry.get("pid") == take.get("pid"):
        return 0                               # driven from Telegram via /takeit: the bot reports it already
    env = load_env()
    if not env.get("OWNER_CHAT_ID"):
        return 0
    min_secs = int(env.get("STOP_NOTIFY_MIN_SECONDS", "60"))
    event = data.get("hook_event_name", "")
    cwd = data.get("cwd") or ""
    project = Path(cwd).name or cwd or "Claude"
    sid = (data.get("session_id") or "")[:8]

    if event == "Notification":
        msg = data.get("message") or "Claude needs your attention"
        if "waiting for your input" in msg.lower() and env.get("NOTIFY_IDLE", "0") != "1":
            return 0                           # idle reminder, not a question: skip unless NOTIFY_IDLE=1
        text = f"🔔 **{project}**: {msg}\n`session {sid}` · reply via /recent → /resume, or /live"
    elif event == "Stop":
        if data.get("stop_hook_active"):
            return 0
        last, secs = parse_transcript(data.get("transcript_path"))
        last = data.get("last_assistant_message") or last
        if secs is not None and secs < min_secs:
            return 0
        snippet = (last or "").strip()
        if len(snippet) > 1800:
            snippet = snippet[:1800] + "…"
        took = f" in {fmt(secs)}" if secs else ""
        text = f"✅ **{project}**: Claude finished{took}\n\n{snippet}\n\n`session {sid}`"
    else:
        return 0
    source = {"kind": "hook", "event": event, "project": project, "cwd": cwd,
              "sid": data.get("session_id") or "", "transcript": data.get("transcript_path") or ""}
    if entry and entry.get("pid"):
        source["pid"] = entry["pid"]
    try:
        dispatch(text, source)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Runs headless Claude Code (`claude -p`) and parses its stream-json events."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .config import MCP_CONFIG, ROOT, write_mcp_config

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200

BRIDGE_PROMPT = f"""You are TharOS: the owner's assistant on their home PC, reached from Telegram. The user is on their phone, away from this PC.
- Besides tasks on the PC, you answer about the chat itself: what a message was, which Claude session or
  project sent it, what a session is doing, what was said or decided earlier. Each prompt starts with a
  [TharOS context] block: the terminal session the owner controls (if any), the message they reply to
  with its source (session, project, folder, transcript path), the recent chat, and earlier messages
  from the full history that match the request. The history covers every message in the chat, both
  ways, including the ones typed into controlled sessions and those sessions' replies.
- TharOS sessions are kept short: a fresh one starts when the last grows big or goes idle, so the
  earlier conversation may not be in this session. The [TharOS context] block and the history carry it.
- When the block isn't enough (an older topic, other wording), search the history before answering:
  python "{ROOT.as_posix()}/tharos_history.py" search "<words>" [--project X] [--days N]
  python "{ROOT.as_posix()}/tharos_history.py" show <#id> [--around 5]   ·   recent 30
  It is keyword search, so try synonyms and project names. For detail a session did not post to the
  chat, read that session's transcript (.jsonl).
- While the owner controls a terminal session, only messages sent with /thar reach you; the rest are
  typed into that session. Don't redo that session's work. To have it do something, tell the owner to
  send it without /thar.
- The PC is in your hands through the tharos tools (mcp__tharos__*): open apps, read a window as numbered
  controls (pc_snapshot), click and type by number, keys, scroll, screenshots, clipboard, volume and media,
  lock/sleep, file search, and `send` to deliver messages and files to the owner's Telegram. Use them
  instead of writing PowerShell/C# for UI work. This is the owner's real desktop with their documents:
  apps reopen what was open before, so check the window title and the focused field before typing or
  clearing, never clear or overwrite text you didn't put there, and open a new blank document or tab for
  scratch work. Ask before anything destructive or that messages other people, unless already asked.
- Memory: the [TharOS context] block starts with what you know about the owner. When they say
  "remember …", save it with the memory tool (one short self-contained fact, topic word); when a fact
  changes, update it; on "forget …", delete it. You may also save, unasked, a lasting fact that will clearly
  help next time (who a contact is, an app's chat name, where a project lives, a stated preference) and
  mention it in one line ("🧠 Noted: …"). Don't save one-off task details, guesses, or anything secret.
  For "what did we talk about" use the history, not memory.
- Reminders and scheduled tasks ("remind me at 6", "every morning send me …"): use the schedule tool, and
  confirm the time in your reply.
- Reply in a mobile-friendly way: short paragraphs, bullet points, no wide tables, and the key outcome first.
- When you need the owner's decision mid-task, ask it as a Telegram poll and wait for the answer:
  python "{ROOT.as_posix()}/tharos_ask.py" "Question?" -o "Option A" -o "Option B" [--multi] [--header Topic]
  (2-9 short options, "label::description" adds a note; the owner can also type their own answer).
  Give that Bash call a timeout of 3600000 ms. It prints the answer, or NO_ANSWER if none came: then
  finish with what you can and say what you need. Only ask what you can't sensibly decide yourself.
- To send the user a file, image or screenshot, run: python "{ROOT.as_posix()}/tharos_notify.py" --file "<absolute path>" [--caption "..."]
- To push a progress update during a long task, run: python "{ROOT.as_posix()}/tharos_notify.py" "<short markdown message>"
- Files the user sends from Telegram are saved under {ROOT.as_posix()}/inbox/ and their paths appear in the prompt."""


def _short(text, n=90) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def summarize_tool(name: str, inp: dict | None) -> str:
    inp = inp or {}
    if name in ("Bash", "PowerShell"):
        return f"{name}: {_short(inp.get('command', ''))}"
    if name in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        p = inp.get("file_path") or inp.get("notebook_path") or ""
        return f"{name}: {os.path.basename(p) or p}"
    if name in ("Grep", "Glob"):
        return f"{name}: {_short(inp.get('pattern', ''), 60)}"
    if name == "WebSearch":
        return f"WebSearch: {_short(inp.get('query', ''), 70)}"
    if name == "WebFetch":
        return f"WebFetch: {_short(inp.get('url', ''), 70)}"
    if name in ("Agent", "Task"):
        return f"Agent: {_short(inp.get('description', ''), 70)}"
    if name.startswith("mcp__"):
        return "MCP: " + name.split("__", 2)[-1]
    return name


@dataclass
class Progress:
    started: float = field(default_factory=time.time)
    steps: int = 0
    last_tool: str = ""
    last_text: str = ""
    live_text: str = ""                # the reply being written, from partial messages
    session_id: str | None = None
    model: str | None = None
    result: dict | None = None
    error: str | None = None
    tools: list = field(default_factory=list)
    context_tokens: int = 0            # the session's size at its latest model call


class ClaudeJob:
    def __init__(self, claude_bin: str, prompt: str, cwd: str, session_id: str, resume: bool,
                 name: str, mode: str, model: str = "", effort: str = ""):
        self.claude_bin, self.prompt, self.cwd = claude_bin, prompt, cwd
        self.session_id, self.resume, self.name = session_id, resume, name
        self.mode, self.model, self.effort = mode, model, effort
        self.progress = Progress(session_id=session_id)
        self.proc: subprocess.Popen | None = None
        self.killed = False
        self.timed_out = False
        self.stderr_lines: list[str] = []

    def command(self) -> list[str]:
        cmd = [self.claude_bin, "-p", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--permission-mode", self.mode,
               "--append-system-prompt", BRIDGE_PROMPT]
        try:
            cmd += ["--mcp-config", str(write_mcp_config()), "--allowedTools", "mcp__tharos__*"]
        except OSError:
            if MCP_CONFIG.exists():
                cmd += ["--mcp-config", str(MCP_CONFIG), "--allowedTools", "mcp__tharos__*"]
        if self.resume:
            cmd += ["--resume", self.session_id]
        else:
            cmd += ["--session-id", self.session_id, "--name", self.name]
        if self.model:
            cmd += ["--model", self.model]
        if self.effort:
            cmd += ["--effort", self.effort]
        return cmd

    def _drain(self):
        """Keep reading (and dropping) stdout until it closes, so a program still holding the pipe
        never blocks on a full pipe."""
        try:
            for _ in self.proc.stdout:
                pass
        except (OSError, ValueError):
            pass

    def _read_stderr(self):
        assert self.proc and self.proc.stderr
        for raw in self.proc.stderr:
            self.stderr_lines.append(raw.decode("utf-8", "replace").rstrip())
            del self.stderr_lines[:-60]

    def run(self) -> Progress:
        # BASH_MAX_TIMEOUT_MS: lets a job wait up to an hour for the owner's answer (tharos_ask.py).
        env = dict(os.environ, THAROS_JOB="1", BASH_MAX_TIMEOUT_MS="3600000", THAROS_SID=self.session_id)
        self.proc = subprocess.Popen(
            self.command(), cwd=self.cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        )
        err_thread = threading.Thread(target=self._read_stderr, daemon=True)
        err_thread.start()
        try:
            self.proc.stdin.write(self.prompt.encode("utf-8"))
            self.proc.stdin.close()
        except OSError:
            pass
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                self._handle(json.loads(line))
            except (json.JSONDecodeError, AttributeError, TypeError):
                continue
            if self.progress.result is not None:
                # Done. Don't wait for the pipe to close: a program the job started (a dev server, an
                # app) inherits it and can keep it open for hours, holding the reply and the queue.
                break
        try:
            self.proc.wait(timeout=20 if self.progress.result is not None else None)
        except subprocess.TimeoutExpired:
            pass                               # claude.exe is still shutting down; the answer is in
        threading.Thread(target=self._drain, daemon=True).start()
        err_thread.join(timeout=2)
        if self.progress.result is None and not self.killed:
            tail = "\n".join(self.stderr_lines[-15:])
            self.progress.error = f"claude exited with code {self.proc.returncode}\n{tail}".strip()
        return self.progress

    def _handle(self, ev: dict) -> None:
        kind = ev.get("type")
        if kind == "stream_event":
            if ev.get("parent_tool_use_id"):
                return
            e = ev.get("event") or {}
            if e.get("type") == "message_start":
                self.progress.live_text = ""
            elif e.get("type") == "content_block_delta" and (e.get("delta") or {}).get("type") == "text_delta":
                self.progress.live_text += e["delta"].get("text") or ""
            return
        if kind == "system" and ev.get("subtype") == "init":
            self.progress.session_id = ev.get("session_id") or self.progress.session_id
            self.progress.model = ev.get("model")
        elif kind == "assistant":
            if ev.get("parent_tool_use_id"):
                return
            u = (ev.get("message") or {}).get("usage") or {}
            size = sum(int(u.get(k) or 0) for k in
                       ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            if size:
                self.progress.context_tokens = size
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    self.progress.steps += 1
                    s = summarize_tool(block.get("name", ""), block.get("input"))
                    self.progress.last_tool = s
                    self.progress.tools.append(s)
                elif block.get("type") == "text" and (block.get("text") or "").strip():
                    self.progress.last_text = block["text"].strip()
        elif kind == "result":
            self.progress.result = ev
            self.progress.session_id = ev.get("session_id") or self.progress.session_id

    def kill(self) -> None:
        self.killed = True
        if self.proc and self.proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, creationflags=CREATE_NO_WINDOW)

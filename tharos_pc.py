#!/usr/bin/env python
"""TharOS MCP server: PC control, clipboard, Telegram delivery, memory and schedules as Claude tools.

Every TharOS job starts it (claude -p --mcp-config state/mcp.json) and it lives for the job, so each
step is an in-process call of a few milliseconds instead of a new PowerShell + Add-Type per step
(5-8 s each before). Windows are read through UI Automation as numbered elements, which Claude
clicks and types into by number; screenshots are for checking what can't be read that way.

Protocol: MCP over stdio (newline-delimited JSON-RPC 2.0). Standard library + the Windows packages
already on the PC (comtypes, pywin32, mss, Pillow), imported on first use.

Try a tool by hand:  python tharos_pc.py call pc_windows
                     python tharos_pc.py call pc_snapshot "{\"window\": \"chrome\"}"
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import __version__  # noqa: E402
from tharos.config import STATE_DIR  # noqa: E402

PROTOCOL = "2025-06-18"
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008


class ToolError(Exception):
    pass


INSTRUCTIONS = (
    "TharOS tools for the owner's Windows PC. To operate an app: pc_open or pc_focus, then pc_snapshot and "
    "act by element id (pc_click, pc_type, pc_key); then_snapshot=true shows the result in the same call. "
    "Screenshots only to check visuals. Deliver results with send.\n"
    "This is the owner's real desktop with their real documents. Apps reopen what was open before "
    "(Notepad restores its tabs, editors their files, browsers their tabs), so before typing, clearing or "
    "pressing keys, check in the snapshot that the window title and the focused control are the ones you "
    "mean. Never select-all/clear, delete or overwrite content you didn't put there yourself unless the "
    "owner asked for exactly that; for scratch text open a new blank document or tab first (ctrl+n / "
    "ctrl+t). Don't close windows or tabs you didn't open. Ask (tharos_ask.py) before anything "
    "destructive or that sends something to other people, unless the owner's request already said so."
)


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


def S(desc):
    return {"type": "string", "description": desc}


def I(desc):
    return {"type": "integer", "description": desc}


def B(desc):
    return {"type": "boolean", "description": desc}


WINDOW = S("Window: app name ('chrome', 'whatsapp'), part of its title, or a handle from pc_windows. "
           "Default: the window you last used, else the one in front.")
THEN = B("Return a fresh pc_snapshot of the window after the action (saves a call when you need to see "
         "the result).")

TOOLS = [
    ("pc_windows", "List open windows (app, title, handle, minimized), front first.", {}),
    ("pc_focus", "Bring a window to the front (restores it if minimized).", {"window_": WINDOW}),
    ("pc_window", "Minimize, maximize, restore or close a window (close only windows you opened).",
     {"window": WINDOW, "action_": {"type": "string", "enum": ["minimize", "maximize", "restore", "close"]}}),
    ("pc_open", "Open an installed app by name ('WhatsApp', 'Spotify', 'Settings'), a file or folder path, "
                "a URL, or a link like 'whatsapp:' or 'ms-settings:display'. Then use pc_snapshot.",
     {"target_": S("App name, path, URL or protocol link")}),
    ("pc_snapshot",
     "Read a window's controls as a numbered list: [12] Button \"Send\" @x,y, with values of text fields, "
     "states (on/off, selected, focused) and visible text. Act on them with pc_click / pc_type by id. "
     "Prefer this to screenshots: it is exact and cheap. Brings the window to the front first (apps like "
     "Chrome only expose pages that are shown). Ids change with every snapshot.",
     {"window": WINDOW, "filter": S("Only elements whose name or value contains this text"),
      "text": B("Include plain text labels and messages (default true)"),
      "limit": I("Max elements (default 150)"),
      "wait_for": S("Wait (up to `timeout` s) until an element containing this text appears"),
      "timeout": I("Seconds for wait_for (default 10, max 60)"),
      "focus": B("Bring the window to the front first (default true)")}),
    ("pc_click", "Click an element from the last pc_snapshot by id, or a point x,y (screen pixels as in the "
                 "snapshot's @x,y; with from_image=true, pixels of the last pc_screenshot).",
     {"id": I("Element id from pc_snapshot"), "x": INT, "y": INT, "from_image": BOOL,
      "button": {"type": "string", "enum": ["left", "right", "middle"]}, "double": BOOL,
      "invoke": B("Press it through UI Automation without the mouse (for covered or off-screen controls)"),
      "then_snapshot": THEN}),
    ("pc_type", "Type text (any language, emoji) into the focused control, or into element `id` first. "
                "Long text is pasted. In chat apps a newline sends the message unless newline='shift+enter'.",
     {"text_": S("Text to type"), "id": I("Element to type into (clicked first)"),
      "clear": B("Select all and replace what's there. Only for fields you are meant to replace "
                 "(a search box, a field you filled): never on a document's existing text"), "enter": B("Press Enter afterwards"),
      "newline": {"type": "string", "enum": ["enter", "shift+enter"], "description": "Key for line breaks"},
      "paste": B("Force paste via the clipboard (restored afterwards) instead of keystrokes"),
      "window": WINDOW, "then_snapshot": THEN}),
    ("pc_key", "Press keys in the window: 'enter', 'esc', 'ctrl+t', 'alt+f4', 'win+d', 'ctrl+shift+n', "
               "'pagedown', 'f5'. Several in order: 'ctrl+l, enter'.",
     {"keys_": S("Key or chord; comma-separate a sequence"), "repeat": I("Times to repeat (default 1)"),
      "window": WINDOW, "then_snapshot": THEN}),
    ("pc_scroll", "Scroll at an element or point, or the window's middle.",
     {"id": INT, "x": INT, "y": INT, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
      "amount": I("Wheel notches (default 5)"), "window": WINDOW, "then_snapshot": THEN}),
    ("pc_drag", "Drag from one point to another (screen pixels).",
     {"x1_": INT, "y1_": INT, "x2_": INT, "y2_": INT}),
    ("pc_screenshot", "See the screen or a window as an image (to check visuals the snapshot can't describe). "
                      "send=true also delivers it to the owner's Telegram.",
     {"window": S("Window to capture; 'screen' for all monitors (default: the window you last used, else screen)"),
      "send": B("Also send it to the owner on Telegram"), "caption": S("Caption when sending"),
      "max_side": I("Longest side in pixels for you to see (default 1600)")}),
    ("pc_clipboard", "Read or set the PC clipboard: text, an image, or files (pasted as files in Explorer, "
                     "chats, mail). get returns the text, the image (you see it) or the file paths.",
     {"action_": {"type": "string", "enum": ["get", "set"]}, "text": S("Text to put on it"),
      "image": S("Path of an image to put on it"), "files": {"type": "array", "items": STR,
                                                             "description": "File paths to put on it"}}),
    ("pc_media", "Media and sound: play_pause, next, previous, stop, mute, unmute, volume (set `level` 0-100 or "
                 "read it), volume_up, volume_down.",
     {"action_": {"type": "string", "enum": ["play_pause", "next", "previous", "stop", "mute", "unmute",
                                              "volume", "volume_up", "volume_down"]},
      "level": I("Volume 0-100 for action=volume")}),
    ("pc_power", "lock the PC, turn the display off, or sleep (sleep starts 20 s later, so your reply can be "
                 "sent first; say so in it).",
     {"action_": {"type": "string", "enum": ["lock", "display_off", "sleep"]}}),
    ("pc_find_files", "Find files by name words (or by content) using the Windows Search index (instant for "
                      "user folders); other folders are scanned for up to 8 s.",
     {"query_": S("Words in the file name, or text for content=true"), "folder": S("Limit to this folder"),
      "content": B("Search inside documents instead of names"), "limit": I("Max results (default 25)")}),
    ("send", "Send the owner a Telegram message and/or files (images arrive as photos). Use for results "
             "they asked to see, or progress on a long task. Faster than tharos_notify.py.",
     {"text": S("Message (Markdown)"), "files": {"type": "array", "items": STR, "description": "Absolute file paths"},
      "caption": S("Caption for the files"), "screenshot": B("Also capture and send the whole screen"),
      "silent": B("No notification sound")}),
    ("memory", "TharOS's long-term memory about the owner (shown at the top of every request). add when the "
               "owner asks you to remember something, or you learn a lasting fact worth knowing next time "
               "(who a contact is, where a project lives, how they like things); update instead of adding a "
               "duplicate; delete on 'forget'. One short fact per entry. Never store passwords, codes or keys.",
     {"action_": {"type": "string", "enum": ["add", "update", "delete", "search", "list"]},
      "text": S("The fact, in a short sentence that stands on its own"), "id": S("m-id for update/delete"),
      "topic": S("One word: contacts, paths, preferences, devices, people, work…"),
      "query": S("Words for search"),
      "owner_asked": B("true if the owner asked you to remember/forget it; false if you chose to")}),
    ("schedule", "Reminders and scheduled tasks. kind=remind sends `text` to the owner at the time; kind=task "
                 "runs `text` as a TharOS request at the time (e.g. 'send me today's weather'). "
                 "when: 'in 20m', '18:30', 'tomorrow 9:00', 'fri 17:00', '2026-12-24 08:00'. "
                 "repeat: daily, weekdays, weekends, weekly, monthly, 'mon,thu', 'every 2h'.",
     {"action_": {"type": "string", "enum": ["add", "list", "delete"]},
      "kind": {"type": "string", "enum": ["remind", "task"]}, "text": STR, "when": STR, "repeat": STR,
      "id": S("s-id for delete")}),
]


def _schema(props: dict) -> dict:
    required = [k[:-1] for k in props if k.endswith("_")]
    out = {"type": "object", "properties": {k.rstrip("_"): v for k, v in props.items()}}
    if required:
        out["required"] = required
    return out


def tool_list() -> list[dict]:
    return [{"name": n, "description": d, "inputSchema": _schema(p)} for n, d, p in TOOLS]


# ============================================================================ the tools
class PC:
    def __init__(self):
        self.hwnd: int | None = None            # the window being worked on
        self.elements: dict = {}                # id -> uia.Element from the last snapshot
        self.shot: tuple[int, int, float] | None = None   # last screenshot: (left, top, scale)
        self._wc = None

    # ---- helpers
    @property
    def wc(self):
        if self._wc is None:
            from tharos import winctl
            winctl.init_dpi()
            self._wc = winctl
        return self._wc

    def _window(self, query, focus: bool = False) -> dict:
        wc = self.wc
        if query in (None, ""):
            if self.hwnd and wc.user32.IsWindow(self.hwnd):
                win = next((w for w in wc.list_windows() if w["hwnd"] == self.hwnd), None)
                if win:
                    query = self.hwnd
        win = wc.find_window(query)
        if not win:
            raise ToolError(f"no open window matches {query!r}. Open windows: "
                            + "; ".join(f"{w['app']}: {w['title'][:50]}" for w in wc.list_windows()[:15]))
        self.hwnd = win["hwnd"]
        if focus and not wc.focus(win["hwnd"]):
            raise ToolError(f"couldn't bring {win['title']!r} to the front (a UAC prompt or the lock "
                            "screen may be in front; try pc_screenshot window='screen')")
        return win

    def _ensure_target(self, window) -> None:
        """Keys and text go to the window being worked on: if something else came in front (another
        app, a terminal), bring it back first. A dialog of the same app is left in front."""
        wc = self.wc
        if window:
            self._window(window, focus=True)
            return
        if not self.hwnd or not wc.user32.IsWindow(self.hwnd):
            return
        fg = wc.user32.GetForegroundWindow()
        if fg != self.hwnd and wc.window_pid(fg) != wc.window_pid(self.hwnd):
            if not wc.focus(self.hwnd):
                raise ToolError("the window you were using is no longer in front and couldn't be refocused")

    def _element(self, id_):
        e = self.elements.get(int(id_))
        if e is None:
            raise ToolError(f"no element {id_} in the last snapshot; take a new pc_snapshot")
        return e

    def _after(self, args: dict, wait: float = 0.6) -> list[dict]:
        if not args.get("then_snapshot"):
            return []
        time.sleep(wait)
        return self.pc_snapshot({"focus": False})

    @staticmethod
    def _text(s: str) -> list[dict]:
        return [{"type": "text", "text": s}]

    # ---- windows
    def pc_windows(self, a):
        rows = [f"{w['hwnd']}: {w['app']} | {w['title'][:80]}" + (" (minimized)" if w["minimized"] else "")
                + (" (front)" if w["foreground"] else "") for w in self.wc.list_windows()]
        return self._text("\n".join(rows) or "(no windows)")

    def pc_focus(self, a):
        win = self._window(a.get("window"), focus=True)
        return self._text(f"in front: {win['app']} | {win['title']}")

    def pc_window(self, a):
        win = self._window(a.get("window"))
        self.wc.window_action(win["hwnd"], a["action"])
        if a["action"] == "close":
            self.hwnd = None
        return self._text(f"{a['action']}: {win['title']}")

    def pc_open(self, a):
        wc = self.wc
        before = {w["hwnd"] for w in wc.list_windows()}
        msg = wc.open_target(a["target"])
        new = None
        for _ in range(30):                     # up to ~6 s for its window
            time.sleep(0.2)
            new = next((w for w in wc.list_windows() if w["hwnd"] not in before), None)
            if new:
                break
        if new:
            self.hwnd = new["hwnd"]
            return self._text(f"{msg}; its window: {new['app']} | {new['title']} (handle {new['hwnd']})")
        return self._text(f"{msg}; no new window yet (it may have reused an open one: see pc_windows)")

    def pc_snapshot(self, a):
        from tharos import uia
        win = self._window(a.get("window"), focus=a.get("focus", True))
        if win.get("minimized") and not a.get("focus", True):
            raise ToolError("the window is minimized: use focus=true")
        limit = max(10, min(int(a.get("limit") or 150), 400))
        want = (a.get("wait_for") or "").strip().lower()
        deadline = time.time() + max(1, min(int(a.get("timeout") or 10), 60))
        while True:
            els, total = uia.snapshot(win["hwnd"], text=a.get("text", True), filter_=a.get("filter") or "",
                                      limit=limit, app=win["app"])
            if not want or any(want in (e.name + " " + e.value).lower() for e in els) or time.time() > deadline:
                break
            time.sleep(0.5)
        self.elements = {e.id: e for e in els}
        head = f"{win['app']} | {win['title']}"
        if want and not any(want in (e.name + " " + e.value).lower() for e in els):
            head += f"\n(waited: nothing containing {a.get('wait_for')!r} appeared)"
        if total > len(els):
            head += f"\n({total - len(els)} more not shown: use filter, or a higher limit)"
        if not els:
            head += "\n(no readable controls: this app may draw its own UI; use pc_screenshot)"
        return self._text(head + "\n" + "\n".join(e.line() for e in els))

    # ---- input
    def pc_click(self, a):
        wc = self.wc
        if a.get("id") is not None:
            from tharos import uia
            e = self._element(a["id"])
            if a.get("invoke"):
                if not uia.invoke(e):
                    raise ToolError("this element can't be pressed without the mouse; click it instead")
                return self._text(f"pressed [{e.id}] {e.name}") + self._after(a)
            self._ensure_target(None)
            rect = uia.current_rect(e) or e.rect
            x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            what = f"[{e.id}] {e.name or uia.TYPES.get(e.type, '')}"
        elif a.get("x") is not None and a.get("y") is not None:
            x, y = int(a["x"]), int(a["y"])
            if a.get("from_image"):
                if not self.shot:
                    raise ToolError("no screenshot taken yet")
                left, top, scale = self.shot
                x, y = round(left + x * scale), round(top + y * scale)
            self._ensure_target(None)
            what = f"({x},{y})"
        else:
            raise ToolError("give id, or x and y")
        wc.click(x, y, a.get("button") or "left", bool(a.get("double")))
        return self._text(f"clicked {what}") + self._after(a)

    def pc_type(self, a):
        wc = self.wc
        text = a.get("text") or ""
        self._ensure_target(a.get("window"))
        if a.get("id") is not None:
            from tharos import uia
            e = self._element(a["id"])
            rect = uia.current_rect(e) or e.rect
            wc.click((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
            time.sleep(0.1)
        if a.get("clear"):
            wc.press("ctrl+a")
            wc.press("delete")
        newline = a.get("newline") or "enter"
        if a.get("paste") or len(text) > 300:
            self._paste(text, newline)
        else:
            wc.type_text(text, newline=newline)
        if a.get("enter"):
            time.sleep(0.05)
            wc.press("enter")
        return self._text(f"typed {len(text)} characters" + (" + Enter" if a.get("enter") else "")) + self._after(a)

    def _paste(self, text: str, newline: str) -> None:
        """Paste through the clipboard, then put back what was on it. (A pasted line break never
        sends a chat message, so `newline` doesn't matter here.)"""
        from tharos import clipboard as cb
        saved = None
        try:
            saved = cb.read(STATE_DIR / "clip_saved")
        except Exception:
            pass
        cb.set_text(text)
        self.wc.press("ctrl+v")
        time.sleep(0.25)
        try:
            if saved and saved["kind"] == "text":
                cb.set_text(saved["text"])
            elif saved and saved["kind"] == "image":
                cb.set_image(saved["path"])
            elif saved and saved["kind"] == "files":
                cb.set_files(saved["files"])
        except Exception:
            pass

    def pc_key(self, a):
        self._ensure_target(a.get("window"))
        seq = [k.strip() for k in str(a.get("keys") or "").split(",") if k.strip()]
        if not seq:
            raise ToolError("no keys given")
        for k in seq:
            try:
                self.wc.parse_combo(k)
            except ValueError as e:
                raise ToolError(str(e))
        for k in seq:
            self.wc.press(k, int(a.get("repeat") or 1))
            time.sleep(0.05)
        return self._text("pressed " + ", ".join(seq)) + self._after(a)

    def pc_scroll(self, a):
        wc = self.wc
        x = y = None
        if a.get("id") is not None:
            from tharos import uia
            e = self._element(a["id"])
            r = uia.current_rect(e) or e.rect
            x, y = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
        elif a.get("x") is not None and a.get("y") is not None:
            x, y = int(a["x"]), int(a["y"])
        else:
            win = self._window(a.get("window"))
            l, t, r, b = wc.window_rect(win["hwnd"])
            x, y = (l + r) // 2, (t + b) // 2
        self._ensure_target(a.get("window"))
        wc.scroll(x, y, a.get("direction") or "down", int(a.get("amount") or 5))
        return self._text(f"scrolled {a.get('direction') or 'down'}") + self._after(a, 0.4)

    def pc_drag(self, a):
        self._ensure_target(None)
        self.wc.drag(a["x1"], a["y1"], a["x2"], a["y2"])
        return self._text("dragged")

    # ---- seeing
    def pc_screenshot(self, a):
        wc = self.wc
        target = a.get("window")
        region = None
        label = "screen"
        if target != "screen" and (target or self.hwnd):
            try:
                win = self._window(target, focus=True)
                l, t, r, b = wc.window_rect(win["hwnd"])
                region = (l, t, r - l, b - t)
                label = win["title"]
            except ToolError:
                if target:
                    raise
        if region is None:
            region = wc.virtual_screen()
        time.sleep(0.15)
        img = wc.grab(region)
        data, scale = wc.encode_jpeg(img, max_side=max(400, min(int(a.get("max_side") or 1600), 2560)))
        self.shot = (region[0], region[1], scale)
        note = (f"{label}: {img.size[0]}x{img.size[1]} screen pixels at ({region[0]},{region[1]})"
                + (f", shown at 1/{scale:.2f}" if scale > 1.01 else "")
                + ". To click a point you see here use pc_click with from_image=true.")
        if a.get("send"):
            path = STATE_DIR / f"shot_{int(time.time())}.jpg"
            wc.screenshot_file(path, region)
            try:
                self._deliver(None, [str(path)], a.get("caption") or f"🖥 {label}"[:200], False)
                note += " Sent to the owner."
            finally:
                path.unlink(missing_ok=True)
        return [{"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"},
                {"type": "text", "text": note}]

    # ---- clipboard, media, power, files
    def pc_clipboard(self, a):
        from tharos import clipboard as cb
        if a["action"] == "get":
            got = cb.read(STATE_DIR / "clipboard")
            if got["kind"] == "text":
                t = got["text"]
                return self._text(t if len(t) <= 20000 else t[:20000] + f"\n… ({len(t)} characters in all)")
            if got["kind"] == "image":
                from PIL import Image
                with Image.open(got["path"]) as im:
                    data, _ = self.wc.encode_jpeg(im)
                return [{"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"},
                        {"type": "text", "text": f"image {got['size'][0]}x{got['size'][1]}, saved as {got['path']}"}]
            if got["kind"] == "files":
                return self._text("files on the clipboard:\n" + "\n".join(got["files"]))
            return self._text("the clipboard is empty")
        if a.get("files"):
            cb.set_files(a["files"])
            return self._text(f"{len(a['files'])} file(s) on the clipboard: Ctrl+V pastes them")
        if a.get("image"):
            cb.set_image(a["image"])
            return self._text("image on the clipboard")
        if a.get("text") is not None:
            cb.set_text(a["text"])
            return self._text(f"text on the clipboard ({len(a['text'])} characters)")
        raise ToolError("set needs text, image or files")

    def pc_media(self, a):
        wc = self.wc
        act = a["action"]
        if act in wc.MEDIA_KEYS:
            wc.press(wc.MEDIA_KEYS[act])
            return self._text(f"{act} pressed")
        if act in ("volume_up", "volume_down"):
            wc.press(act, 5)                     # 5 steps of 2 %
            return self._text(json.dumps(wc.volume()))
        if act in ("mute", "unmute"):
            return self._text(json.dumps(wc.volume(mute=act == "mute")))
        if a.get("level") is not None:
            return self._text(json.dumps(wc.volume(level=int(a["level"]), mute=False if int(a["level"]) > 0 else None)))
        return self._text(json.dumps(wc.volume()))

    def pc_power(self, a):
        act = a["action"]
        if act == "lock":
            self.wc.lock()
            return self._text("locked (mouse and keyboard tools can't act until it's unlocked)")
        if act == "display_off":
            self.wc.display_off()
            return self._text("display off")
        code = "import time,ctypes;time.sleep(20);ctypes.windll.powrprof.SetSuspendState(0,0,0)"
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
        subprocess.Popen([str(pyw), "-c", code], creationflags=CREATE_NO_WINDOW | DETACHED,
                         close_fds=True)
        return self._text("the PC goes to sleep in 20 s; TharOS will be offline until it wakes")

    def pc_find_files(self, a):
        hits = self.wc.find_files(a["query"], a.get("folder"), int(a.get("limit") or 25), bool(a.get("content")))
        if not hits:
            return self._text("no files found")
        return self._text("\n".join(f"{h['path']}  ({h['size'] // 1024} KB, {h['modified']})" for h in hits))

    # ---- TharOS
    def _source(self) -> dict:
        sid = os.environ.get("THAROS_SID", "")
        src = {"kind": "job" if os.environ.get("THAROS_JOB") else "session", "cwd": os.getcwd(),
               "project": Path(os.getcwd()).name}
        if sid:
            src["sid"] = sid
        return src

    def _deliver(self, text, files, caption, silent) -> list[int]:
        from tharos import ledger
        from tharos.config import load_config
        from tharos.messaging import send_file, send_markdown
        from tharos.telegram_api import Bot
        if not hasattr(self, "_bot"):
            cfg = load_config()
            if not cfg.owner_id:
                raise ToolError("TharOS isn't paired with a Telegram account yet")
            self._bot, self._owner = Bot(cfg.token), cfg.owner_id
        src, ids = self._source(), []
        if text:
            got = send_markdown(self._bot, self._owner, text, silent=bool(silent))
            ledger.record(got, "out", src, text)
            ids += got
        for f in files or []:
            if not Path(f).is_file():
                raise ToolError(f"file not found: {f}")
            cap = caption or Path(f).name
            mid = send_file(self._bot, self._owner, f, caption=cap)
            ledger.record(mid, "out", src, cap, files=[f])
            ids.append(mid)
        return ids

    def send(self, a):
        files = list(a.get("files") or [])
        shot = None
        if a.get("screenshot"):
            shot = STATE_DIR / f"screen_{int(time.time())}.jpg"
            self.wc.screenshot_file(shot)
            files.insert(0, str(shot))
        if not a.get("text") and not files:
            raise ToolError("nothing to send")
        try:
            ids = self._deliver(a.get("text"), files, a.get("caption"), a.get("silent"))
        finally:
            if shot:
                shot.unlink(missing_ok=True)
        return self._text(f"sent ({len(ids)} message{'s' if len(ids) != 1 else ''})")

    def memory(self, a):
        from tharos import memory as m
        act = a["action"]
        try:
            if act == "add":
                it, how = m.add(a.get("text") or "", a.get("topic") or "",
                                by="owner" if a.get("owner_asked", True) else "tharos")
                return self._text(("saved " if how == "added" else "already known: ") + m.line(it))
            if act == "update":
                it = m.update(a.get("id") or "", a.get("text"), a.get("topic"))
                return self._text("updated " + m.line(it))
            if act == "delete":
                it = m.delete(a.get("id") or "")
                return self._text("forgot " + m.line(it))
            if act == "search":
                hits = m.search(a.get("query") or a.get("text") or "")
                return self._text("\n".join(map(m.line, hits)) or "nothing matches")
            its = m.items()
            return self._text("\n".join(map(m.line, its)) or "memory is empty")
        except m.MemoryError_ as e:
            raise ToolError(str(e))

    def schedule(self, a):
        from tharos import schedule as sc
        act = a["action"]
        try:
            if act == "add":
                it = sc.add(a.get("text") or "", a.get("when") or "", a.get("repeat") or "",
                            kind=a.get("kind") or "remind", by="tharos")
                return self._text("scheduled " + sc.line(it))
            if act == "delete":
                return self._text("removed " + sc.line(sc.delete(a.get("id") or "")))
            return self._text("\n".join(map(sc.line, sc.items())) or "nothing scheduled")
        except sc.ScheduleError as e:
            raise ToolError(str(e))


# ============================================================================ the protocol
def call_tool(pc: PC, name: str, args: dict) -> dict:
    fn = getattr(pc, name, None) if name in {t[0] for t in TOOLS} else None
    if fn is None:
        return {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True}
    try:
        return {"content": fn(args or {})}
    except ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception as e:                       # report, never crash the server
        log(traceback.format_exc())
        return {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}


def log(msg: str) -> None:
    try:
        sys.stderr.write(msg.rstrip() + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def serve() -> int:
    out = sys.stdout.buffer
    sys.stdout = sys.stderr                      # a stray print must never corrupt the protocol
    pc = PC()

    def reply(msg: dict) -> None:
        out.write(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n")
        out.flush()

    for raw in sys.stdin.buffer:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            reply({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:                          # a notification: nothing to answer
            continue
        if method == "initialize":
            ver = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
            reply({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "tharos", "version": __version__},
                "instructions": INSTRUCTIONS}})
        elif method == "tools/list":
            reply({"jsonrpc": "2.0", "id": mid, "result": {"tools": tool_list()}})
        elif method == "tools/call":
            p = msg.get("params") or {}
            reply({"jsonrpc": "2.0", "id": mid, "result": call_tool(pc, p.get("name", ""), p.get("arguments") or {})})
        elif method == "ping":
            reply({"jsonrpc": "2.0", "id": mid, "result": {}})
        else:
            reply({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}})
    return 0


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "call":
        args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        res = call_tool(PC(), sys.argv[2], args)
        for c in res["content"]:
            print(c["text"] if c["type"] == "text" else f"[image {len(c['data']) * 3 // 4 // 1024} KB]")
        return 1 if res.get("isError") else 0
    return serve()


if __name__ == "__main__":
    sys.exit(main())

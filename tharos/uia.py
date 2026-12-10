"""Windows UI Automation (via comtypes): read a window's controls as a short numbered list, so Claude
acts on "[12] Button 'Send'" instead of guessing pixels from a screenshot.

One FindAllBuildCache call fetches every element with its name, type, rectangle and value in bulk
(about 0.05-0.2 s per window); reading uncached properties one by one costs a cross-process call each.
Chromium and Electron apps (Chrome, Edge, VS Code, WhatsApp, Teams…) switch their accessibility tree
on only when a client asks, so a thin first result is retried once.
"""
from __future__ import annotations

import ctypes
import time

_U = None
_uia = None
_warmed: set[int] = set()        # Chromium-family windows already asked once in this process
CHROMIUM = {"chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe", "code.exe", "whatsapp.exe",
            "ms-teams.exe", "slack.exe", "discord.exe", "spotify.exe", "notion.exe", "figma.exe", "obsidian.exe",
            "msedgewebview2.exe", "claude.exe", "cursor.exe"}

# UIA control type ids
TYPES = {50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit",
         50005: "Link", 50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar",
         50011: "MenuItem", 50012: "ProgressBar", 50013: "Radio", 50014: "ScrollBar", 50015: "Slider",
         50016: "Spinner", 50017: "StatusBar", 50018: "Tab", 50019: "TabItem", 50020: "Text",
         50021: "ToolBar", 50022: "ToolTip", 50023: "Tree", 50024: "TreeItem", 50025: "Custom",
         50026: "Group", 50027: "Thumb", 50028: "DataGrid", 50029: "DataItem", 50030: "Document",
         50031: "SplitButton", 50032: "Window", 50033: "Pane", 50034: "Header", 50035: "HeaderItem",
         50036: "Table", 50037: "TitleBar", 50038: "Separator"}
INTERACTIVE = {50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50024,
               50029, 50030, 50031, 50035}
READABLE = {50020, 50006, 50034, 50017}          # text, images with alt text, headers, status bars

P_NAME, P_TYPE, P_RECT, P_ENABLED, P_OFFSCREEN = 30005, 30003, 30001, 30010, 30022
P_FOCUSABLE, P_HASFOCUS, P_VALUE, P_TOGGLE, P_SELECTED, P_EXPAND = 30009, 30008, 30045, 30086, 30079, 30070


def _init():
    global _U, _uia
    if _uia is None:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        _U = U
        _uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
    return _uia, _U


class Element:
    __slots__ = ("id", "el", "type", "name", "rect", "value", "state", "enabled")

    def __init__(self, id_, el, type_, name, rect, value, state, enabled):
        self.id, self.el, self.type, self.name = id_, el, type_, name
        self.rect, self.value, self.state, self.enabled = rect, value, state, enabled

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2

    def line(self) -> str:
        kind = TYPES.get(self.type, str(self.type))
        s = f"[{self.id}] {kind}"
        if self.name:
            s += f' "{_clip(self.name, 90)}"'
        if self.value and self.value != self.name:
            s += f" = {_clip(self.value, 120)!r}"
        if self.state:
            s += f" ({self.state})"
        if not self.enabled:
            s += " (disabled)"
        x, y = self.center
        return s + f" @{x},{y}"


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _cached(el, pid):
    try:
        return el.GetCachedPropertyValue(pid)
    except Exception:
        return None


def snapshot(hwnd: int, text: bool = True, filter_: str = "", limit: int = 150,
             start_id: int = 1, app: str = "") -> tuple[list[Element], int]:
    """Visible elements of a window, top to bottom. Returns (elements, total before the limit)."""
    uia, U = _init()
    root = uia.ElementFromHandle(ctypes.c_void_p(hwnd))
    cr = uia.CreateCacheRequest()
    for pid in (P_NAME, P_TYPE, P_RECT, P_ENABLED, P_FOCUSABLE, P_HASFOCUS, P_VALUE, P_TOGGLE, P_SELECTED,
                P_EXPAND):
        cr.AddProperty(pid)
    cond = uia.CreatePropertyCondition(P_OFFSCREEN, False)

    def fetch():
        arr = root.FindAllBuildCache(U.TreeScope_Descendants, cond, cr)
        return [arr.GetElement(i) for i in range(arr.Length)]

    raw = fetch()
    # Chromium/Electron build the page's tree only after a client first asks, so the first look at
    # such a window (or any thin result) waits a moment and asks again.
    if len(raw) < 25 or (app.lower() in CHROMIUM and hwnd not in _warmed):
        _warmed.add(hwnd)
        for _ in range(3):
            time.sleep(0.4)
            again = fetch()
            grew = len(again) > len(raw) + 3
            raw = again if len(again) >= len(raw) else raw
            if not grew:
                break
    wl, wt, wr, wb = _win_rect(root)
    want = filter_.lower().strip()
    items, seen = [], set()
    for el in raw:
        try:
            t = el.CachedControlType
            r = el.CachedBoundingRectangle
            rect = (r.left, r.top, r.right, r.bottom)
        except Exception:
            continue
        if rect[2] - rect[0] < 2 or rect[3] - rect[1] < 2:
            continue
        if rect[2] <= wl or rect[0] >= wr or rect[3] <= wt or rect[1] >= wb:   # outside the window
            continue
        name = (el.CachedName or "").strip()
        focusable = bool(_cached(el, P_FOCUSABLE))
        if t not in INTERACTIVE and not (text and t in READABLE and name) and not (focusable and name):
            continue
        value = ""
        if t in (50004, 50003, 50030, 50015, 50016):
            v = _cached(el, P_VALUE)
            value = str(v) if v not in (None, "") else ""
        state = []
        tg = _cached(el, P_TOGGLE)
        if t in (50002,) or (tg not in (None, 2) and t in (50000, 50031)):
            if tg in (0, 1):
                state.append("on" if tg == 1 else "off")
        if _cached(el, P_SELECTED) is True:
            state.append("selected")
        ex = _cached(el, P_EXPAND)
        if ex in (0, 1) and t in (50003, 50024, 50011, 50031):
            state.append("expanded" if ex == 1 else "collapsed")
        if _cached(el, P_HASFOCUS):
            state.append("focused")
        if not name and not value and t not in (50004, 50030):
            continue                         # an unnamed button or item can't be told apart
        key = (t, name, value, rect)
        if key in seen:
            continue
        seen.add(key)
        if want and want not in name.lower() and want not in value.lower():
            continue
        enabled = _cached(el, P_ENABLED)
        items.append(Element(0, el, t, name, rect, value, ", ".join(state), enabled is not False))
    items.sort(key=lambda e: (e.rect[1] // 8, e.rect[0]))   # reading order, rows tolerant to jitter
    total = len(items)
    if total > limit:
        # Keep the interactive ones first; drop plain text past the limit.
        act = [e for e in items if e.type in INTERACTIVE]
        rest = [e for e in items if e.type not in INTERACTIVE]
        keep = set(map(id, (act + rest)[:limit]))
        items = [e for e in items if id(e) in keep]
    for i, e in enumerate(items, start_id):
        e.id = i
    return items, total


def _win_rect(root) -> tuple[int, int, int, int]:
    try:
        r = root.CurrentBoundingRectangle
        return r.left, r.top, r.right, r.bottom
    except Exception:
        return -10 ** 6, -10 ** 6, 10 ** 6, 10 ** 6


def current_rect(e: Element) -> tuple[int, int, int, int] | None:
    """The element's rectangle now (it may have moved or scrolled since the snapshot)."""
    try:
        r = e.el.CurrentBoundingRectangle
        if r.right - r.left >= 1 and r.bottom - r.top >= 1:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def set_focus(e: Element) -> bool:
    try:
        e.el.SetFocus()
        return True
    except Exception:
        return False


def invoke(e: Element) -> bool:
    """Press a control without the mouse (InvokePattern), for controls that are hidden or covered."""
    _, U = _init()
    try:
        pat = e.el.GetCurrentPattern(10000)                              # UIA_InvokePatternId
        if pat:
            pat.QueryInterface(U.IUIAutomationInvokePattern).Invoke()
            return True
    except Exception:
        pass
    return False


def set_value(e: Element, text: str) -> bool:
    _, U = _init()
    try:
        pat = e.el.GetCurrentPattern(10002)                              # UIA_ValuePatternId
        if pat:
            pat.QueryInterface(U.IUIAutomationValuePattern).SetValue(text)
            return True
    except Exception:
        pass
    return False

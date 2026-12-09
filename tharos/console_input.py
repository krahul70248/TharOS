"""Type into another process's console window, so /takeit can drive a live Claude Code terminal.

Uses AttachConsole + WriteConsoleInputW. Works for console and ConPTY hosts (VS Code terminal,
Windows Terminal, conhost) without focusing the window. It does NOT work for processes without a
console (e.g. the VS Code Claude chat panel). AttachConsole is process-wide, so the bot runs this
as a short-lived helper process:

    python -m tharos.console_input <pid> text <base64 utf-8 | -> [--no-enter]   # "-": base64 on stdin
    python -m tharos.console_input <pid> key <name>          # esc, enter, up, down, 1, shift+tab, …
    python -m tharos.console_input <pid> probe               # can we attach? (writes nothing)

Exit codes: 0 ok · 2 can't attach (no console / process gone) · 3 can't write · 4 bad arguments.
"""
from __future__ import annotations

import base64
import ctypes
import sys
import time
from ctypes import wintypes

KEY_EVENT = 0x0001
SHIFT, LCTRL, ENHANCED = 0x0010, 0x0008, 0x0100
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING = 0x1, 0x2, 3
INVALID_HANDLE = wintypes.HANDLE(-1).value

# name -> (virtual key, character, control-key state)
KEYS = {
    "enter": (0x0D, "\r", 0), "esc": (0x1B, "\x1b", 0), "tab": (0x09, "\t", 0),
    "shift+tab": (0x09, "\t", SHIFT), "backspace": (0x08, "\b", 0), "space": (0x20, " ", 0),
    "up": (0x26, "\0", ENHANCED), "down": (0x28, "\0", ENHANCED),
    "left": (0x25, "\0", ENHANCED), "right": (0x27, "\0", ENHANCED),
    "ctrl+c": (0x43, "\x03", LCTRL),
    **{str(d): (0x30 + d, str(d), 0) for d in range(10)},
}


class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [("bKeyDown", wintypes.BOOL), ("wRepeatCount", wintypes.WORD),
                ("wVirtualKeyCode", wintypes.WORD), ("wVirtualScanCode", wintypes.WORD),
                ("UnicodeChar", wintypes.WCHAR), ("dwControlKeyState", wintypes.DWORD)]


class _EVENT(ctypes.Union):
    _fields_ = [("KeyEvent", KEY_EVENT_RECORD), ("_pad", ctypes.c_byte * 16)]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [("EventType", wintypes.WORD), ("Event", _EVENT)]


def _key_records(vk: int, ch: str, state: int) -> list[INPUT_RECORD]:
    u32 = ctypes.windll.user32
    scan = u32.MapVirtualKeyW(vk, 0) if vk else 0
    recs = []
    for down in (True, False):
        r = INPUT_RECORD()
        r.EventType = KEY_EVENT
        k = r.Event.KeyEvent
        k.bKeyDown, k.wRepeatCount, k.wVirtualKeyCode = down, 1, vk
        k.wVirtualScanCode, k.UnicodeChar, k.dwControlKeyState = scan, ch, state
        recs.append(r)
    return recs


def _char_records(ch: str) -> list[INPUT_RECORD]:
    vk_scan = ctypes.windll.user32.VkKeyScanW(ctypes.c_wchar(ch)) if len(ch) == 1 and ord(ch) < 0x10000 else -1
    if vk_scan in (-1, 0xFFFF):
        vk, state = 0, 0                       # not on the keyboard layout (Sinhala, emoji…): char only
    else:
        vk, state = vk_scan & 0xFF, SHIFT if vk_scan & 0x100 else 0
    data = ch.encode("utf-16-le")
    units = [data[i:i + 2].decode("utf-16-le", "surrogatepass") for i in range(0, len(data), 2)]
    return [rec for u in units for rec in _key_records(vk, u, state)]


def _write(handle, records: list[INPUT_RECORD]) -> bool:
    k32 = ctypes.windll.kernel32
    for i in range(0, len(records), 256):
        chunk = records[i:i + 256]
        arr = (INPUT_RECORD * len(chunk))(*chunk)
        written = wintypes.DWORD(0)
        if not k32.WriteConsoleInputW(handle, arr, len(chunk), ctypes.byref(written)):
            return False
    return True


def type_into(pid: int, text: str | None = None, key: str | None = None, enter: bool = True) -> int:
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.FreeConsole()
    if not k32.AttachConsole(pid):
        return 2
    try:
        k32.SetConsoleCtrlHandler(None, True)   # never let an injected Ctrl+C kill this helper
        h = k32.CreateFileW("CONIN$", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                            None, OPEN_EXISTING, 0, None)
        if not h or h == INVALID_HANDLE:
            return 3
        try:
            if key is not None:
                return 0 if _write(h, _key_records(*KEYS[key])) else 3
            text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
            # The whole message is written in one burst, which Claude Code's TUI treats as a paste: an Enter
            # inside the burst becomes a line break, and only the separate Enter below submits the prompt.
            recs: list[INPUT_RECORD] = []
            for ch in text:
                recs += _key_records(*KEYS["enter"]) if ch == "\n" else _char_records(ch)
            if not _write(h, recs):
                return 3
            if enter:
                time.sleep(0.35)                # let the TUI take the text before submitting it
                if not _write(h, _key_records(*KEYS["enter"])):
                    return 3
            return 0
        finally:
            k32.CloseHandle(h)
    finally:
        k32.FreeConsole()


def probe(pid: int) -> int:
    """0 if we could type into this process's console, 2 if not. Writes nothing."""
    k32 = ctypes.windll.kernel32
    k32.FreeConsole()
    ok = k32.AttachConsole(pid)
    k32.FreeConsole()
    return 0 if ok else 2


def main(argv: list[str]) -> int:
    if len(argv) < 2 or not argv[0].isdigit() or argv[1] not in ("text", "key", "probe"):
        print(__doc__, file=sys.stderr)
        return 4
    pid, mode = int(argv[0]), argv[1]
    if mode == "probe":
        return probe(pid)
    value = argv[2] if len(argv) > 2 else "-"
    if mode == "key":
        if value.lower() not in KEYS:
            return 4
        return type_into(pid, key=value.lower())
    raw = sys.stdin.read().strip() if value == "-" else value     # "-": base64 text on stdin (no length limit)
    text = base64.b64decode(raw).decode("utf-8")
    return type_into(pid, text=text, enter="--no-enter" not in argv[3:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

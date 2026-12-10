"""Windows desktop control through Win32 (ctypes): windows, focus, keyboard and mouse input,
screenshots, volume and media keys, power actions, launching apps, and indexed file search.

Used by the TharOS MCP server (tharos_pc.py), which keeps one process alive for a whole job, so
every action is an in-process call (milliseconds) instead of a new PowerShell + Add-Type per step.
Coordinates are physical screen pixels: call init_dpi() once at start so window rects, UI
Automation and the cursor all agree on high-DPI screens.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import io
import json
import os
import subprocess
import time
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

CREATE_NO_WINDOW = 0x08000000
ULONG_PTR = ctypes.c_size_t

# ----------------------------------------------------------------------------- signatures
user32.GetForegroundWindow.restype = W.HWND
user32.GetWindowTextLengthW.argtypes = [W.HWND]
user32.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [W.HWND]
user32.IsWindow.argtypes = [W.HWND]
user32.IsIconic.argtypes = [W.HWND]
user32.IsZoomed.argtypes = [W.HWND]
user32.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [W.HWND]
user32.BringWindowToTop.argtypes = [W.HWND]
user32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
user32.GetWindowThreadProcessId.restype = W.DWORD
user32.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
user32.GetWindowLongPtrW.argtypes = [W.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(W.POINT)]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.MapVirtualKeyW.argtypes = [W.UINT, W.UINT]
user32.MapVirtualKeyW.restype = W.UINT
user32.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT,
                                       ctypes.POINTER(ULONG_PTR)]
user32.LockWorkStation.restype = W.BOOL
kernel32.GetCurrentThreadId.restype = W.DWORD
kernel32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
kernel32.OpenProcess.restype = W.HANDLE
kernel32.CloseHandle.argtypes = [W.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
dwmapi.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD]

EnumWindowsProc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, W.LPARAM]


def init_dpi() -> None:
    """Per-monitor DPI awareness, so all coordinates are physical pixels. Call before any window work."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


# ----------------------------------------------------------------------------- windows
def _text(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd) -> int:
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_proc_names: dict[int, str] = {}


def process_name(pid: int) -> str:
    if pid in _proc_names:
        return _proc_names[pid]
    name = ""
    h = kernel32.OpenProcess(0x1000, False, pid)                      # QUERY_LIMITED_INFORMATION
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = W.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
    _proc_names[pid] = name
    return name


def _cloaked(hwnd) -> bool:
    val = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(val), ctypes.sizeof(val))   # DWMWA_CLOAKED
    return bool(val.value)


def window_rect(hwnd) -> tuple[int, int, int, int]:
    """Visible bounds (left, top, right, bottom), without the invisible resize border."""
    r = W.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:   # EXTENDED_FRAME_BOUNDS
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def list_windows() -> list[dict]:
    """Top-level app windows a person would see, in z-order (front first)."""
    out: list[dict] = []
    fg = user32.GetForegroundWindow()

    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd) or _cloaked(hwnd):
                return True
            if user32.GetWindowLongPtrW(hwnd, -20) & 0x80:              # WS_EX_TOOLWINDOW
                return True
            title = _text(hwnd)
            if not title or _class(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
                return True
            pid = window_pid(hwnd)
            out.append({"hwnd": int(hwnd), "title": title, "app": process_name(pid), "pid": pid,
                        "minimized": bool(user32.IsIconic(hwnd)), "foreground": hwnd == fg})
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def find_window(query: str | int | None) -> dict | None:
    """A window by handle, title or app name ("whatsapp", "chrome.exe", "Notepad"); front-most match.
    Empty = the foreground window."""
    wins = list_windows()
    if query in (None, "", "foreground", "active"):
        fg = user32.GetForegroundWindow()
        hit = next((w for w in wins if w["hwnd"] == fg), None)
        if hit:
            return hit
        title = _text(fg)
        return {"hwnd": int(fg), "title": title, "app": process_name(window_pid(fg)), "pid": window_pid(fg),
                "minimized": False, "foreground": True} if fg else None
    if isinstance(query, int) or str(query).isdigit():
        return next((w for w in wins if w["hwnd"] == int(query)), None)
    q = str(query).lower().strip()
    qa = q[:-4] if q.endswith(".exe") else q
    for test in (lambda w: w["app"].lower() in (q, qa + ".exe"),
                 lambda w: w["title"].lower() == q,
                 lambda w: q in w["title"].lower(),
                 lambda w: qa in w["app"].lower()):
        hit = next((w for w in wins if test(w)), None)
        if hit:
            return hit
    return None


def focus(hwnd: int) -> bool:
    """Restore and bring a window to the front. Windows only lets the process that had the last input
    change the foreground, so send a no-op mouse input first, then fall back to AttachThreadInput."""
    hwnd = W.HWND(hwnd)
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                                      # SW_RESTORE
    if user32.GetForegroundWindow() == hwnd.value:
        return True
    _send([_mouse(0, 0, 0x0001)])                                        # MOUSEEVENTF_MOVE by 0
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() != hwnd.value:
        fg = user32.GetForegroundWindow()
        a = user32.GetWindowThreadProcessId(fg, None)
        b = kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(b, a, True)
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            user32.AttachThreadInput(b, a, False)
    for _ in range(20):
        if user32.GetForegroundWindow() == hwnd.value:
            time.sleep(0.05)                                             # let it take keyboard focus
            return True
        time.sleep(0.025)
    return False


def window_action(hwnd: int, action: str) -> None:
    codes = {"minimize": 6, "maximize": 3, "restore": 9}
    if action == "close":
        user32.PostMessageW(W.HWND(hwnd), 0x0010, 0, 0)                 # WM_CLOSE
    else:
        user32.ShowWindow(W.HWND(hwnd), codes[action])


# ----------------------------------------------------------------------------- input
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = W.UINT

KEYUP, UNICODE, EXTENDED = 0x0002, 0x0004, 0x0001

VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11,
    "control": 0x11, "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "end": 0x23,
    "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "printscreen": 0x2C,
    "insert": 0x2D, "delete": 0x2E, "del": 0x2E, "win": 0x5B, "windows": 0x5B, "menu": 0x5D,
    "apps": 0x5D, "numlock": 0x90, "scrolllock": 0x91,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF, "next_track": 0xB0,
    "prev_track": 0xB1, "stop_media": 0xB2, "play_pause": 0xB3,
    ";": 0xBA, "=": 0xBB, "plus": 0xBB, ",": 0xBC, "-": 0xBD, "minus": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
VK.update({chr(c): c for c in range(0x30, 0x3A)})                     # 0-9
VK.update({chr(c).lower(): c for c in range(0x41, 0x5B)})             # a-z
_EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5D, 0x2C, 0x90,
                 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}
_MODIFIERS = {"shift", "ctrl", "control", "alt", "win", "windows"}


def _key(vk: int, up: bool = False) -> INPUT:
    flags = (KEYUP if up else 0) | (EXTENDED if vk in _EXTENDED_VKS else 0)
    return INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)))


def _uni(unit: int, up: bool = False) -> INPUT:
    return INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(0, unit, UNICODE | (KEYUP if up else 0), 0, 0)))


def _mouse(dx: int, dy: int, flags: int, data: int = 0) -> INPUT:
    return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))


def _send(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError("Windows blocked the input (a UAC prompt or the lock screen may be in front)")


def parse_combo(combo: str) -> list[int]:
    """"ctrl+shift+t" -> [VK_CONTROL, VK_SHIFT, 'T']. Raises ValueError on an unknown key."""
    c = combo.replace(" ", "").lower()
    if c.endswith("++") or c == "+":                                    # "ctrl++" = ctrl and the plus key
        c = c[:-1] + "plus"
    parts = [p for p in c.split("+") if p]
    out = []
    for p in parts:
        if p not in VK:
            raise ValueError(f"unknown key {p!r}")
        out.append(VK[p])
    if not out:
        raise ValueError("no key given")
    return out


def press(combo: str, repeat: int = 1) -> None:
    """Press a key or a chord: "enter", "ctrl+t", "alt+f4", "win+d", "shift+tab"."""
    vks = parse_combo(combo)
    for _ in range(max(1, min(repeat, 100))):
        _send([_key(v) for v in vks] + [_key(v, True) for v in reversed(vks)])
        time.sleep(0.02)


def type_text(text: str, newline: str = "enter") -> None:
    """Type any text (any language, emoji) as Unicode keystrokes. Newlines press `newline`
    ("enter" or "shift+enter": the latter makes a line break in chat apps instead of sending)."""
    batch: list[INPUT] = []

    def flush():
        if batch:
            _send(batch)
            batch.clear()
            time.sleep(0.01)

    for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n":
            flush()
            press(newline)
            continue
        if ch == "\t":
            flush()
            press("tab")
            continue
        data = ch.encode("utf-16-le")
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i:i + 2], "little")
            batch += [_uni(unit), _uni(unit, True)]
        if len(batch) >= 120:
            flush()
    flush()


def cursor_pos() -> tuple[int, int]:
    p = W.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    down, up = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}[button]
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    for i in range(2 if double else 1):
        _send([_mouse(0, 0, down), _mouse(0, 0, up)])
        if double and i == 0:
            time.sleep(0.06)


def scroll(x: int | None, y: int | None, direction: str = "down", amount: int = 3) -> None:
    if x is not None and y is not None:
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
    notches = max(1, min(int(amount), 50))
    horizontal = direction in ("left", "right")
    sign = 1 if direction in ("up", "right") else -1
    flag = 0x01000 if horizontal else 0x0800                             # HWHEEL / WHEEL
    for _ in range(notches):
        _send([_mouse(0, 0, flag, sign * 120)])
        time.sleep(0.015)


def drag(x1: int, y1: int, x2: int, y2: int) -> None:
    user32.SetCursorPos(int(x1), int(y1))
    time.sleep(0.05)
    _send([_mouse(0, 0, 0x0002)])
    steps = 12
    for i in range(1, steps + 1):
        user32.SetCursorPos(int(x1 + (x2 - x1) * i / steps), int(y1 + (y2 - y1) * i / steps))
        time.sleep(0.015)
    _send([_mouse(0, 0, 0x0004)])


# ----------------------------------------------------------------------------- screenshots
def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of all monitors together."""
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
            user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


def grab(region: tuple[int, int, int, int] | None = None):
    """A PIL image of (left, top, width, height), default all monitors. mss is fastest, then Pillow.
    mss makes the process DPI-aware itself, so the full screen is right even without init_dpi()."""
    from PIL import Image
    try:
        import mss
        with mss.mss() as s:
            if region is None:
                m = s.monitors[0]
                region = (m["left"], m["top"], m["width"], m["height"])
            left, top, width, height = region
            if width <= 0 or height <= 0:
                raise ValueError("empty capture region (is the window minimized?)")
            raw = s.grab({"left": left, "top": top, "width": width, "height": height})
            return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    except ImportError:
        from PIL import ImageGrab
        if region is None:
            return ImageGrab.grab(all_screens=True)
        left, top, width, height = region
        return ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True)


def encode_jpeg(img, max_side: int = 1600, quality: int = 75) -> tuple[bytes, float]:
    """JPEG bytes, downscaled so the longer side is at most max_side. Returns (bytes, scale), where
    screen pixels = image pixels * scale."""
    scale = 1.0
    w, h = img.size
    if max(w, h) > max_side:
        scale = max(w, h) / max_side
        from PIL import Image
        img = img.resize((max(1, round(w / scale)), max(1, round(h / scale))), Image.BILINEAR)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality, optimize=False)
    return buf.getvalue(), scale


def screenshot_file(path: Path, region=None, max_side: int = 2560) -> Path:
    data, _ = encode_jpeg(grab(region), max_side=max_side, quality=85)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ----------------------------------------------------------------------------- media and volume
def _endpoint_volume():
    """The default speaker's IAudioEndpointVolume (Core Audio, via comtypes)."""
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class IAudioEndpointVolume(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [
            COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], ctypes.c_void_p, "p")),
            COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], ctypes.c_void_p, "p")),
            COMMETHOD([], HRESULT, "GetChannelCount", (["out", "retval"], ctypes.POINTER(ctypes.c_uint), "n")),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], ctypes.c_float, "db"),
                      (["in"], ctypes.POINTER(GUID), "ctx")),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], ctypes.c_float, "level"),
                      (["in"], ctypes.POINTER(GUID), "ctx")),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out", "retval"], ctypes.POINTER(ctypes.c_float), "db")),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar",
                      (["out", "retval"], ctypes.POINTER(ctypes.c_float), "level")),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], ctypes.c_uint, "ch"),
                      (["in"], ctypes.c_float, "db"), (["in"], ctypes.POINTER(GUID), "ctx")),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], ctypes.c_uint, "ch"),
                      (["in"], ctypes.c_float, "level"), (["in"], ctypes.POINTER(GUID), "ctx")),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], ctypes.c_uint, "ch"),
                      (["out", "retval"], ctypes.POINTER(ctypes.c_float), "db")),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], ctypes.c_uint, "ch"),
                      (["out", "retval"], ctypes.POINTER(ctypes.c_float), "level")),
            COMMETHOD([], HRESULT, "SetMute", (["in"], ctypes.c_int, "mute"), (["in"], ctypes.POINTER(GUID), "ctx")),
            COMMETHOD([], HRESULT, "GetMute", (["out", "retval"], ctypes.POINTER(ctypes.c_int), "mute")),
        ]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Activate", (["in"], ctypes.POINTER(GUID), "iid"), (["in"], ctypes.c_uint, "ctx"),
                      (["in"], ctypes.c_void_p, "params"),
                      (["out", "retval"], ctypes.POINTER(ctypes.POINTER(IUnknown)), "out")),
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], ctypes.c_int, "flow"), (["in"], ctypes.c_uint, "mask"),
                      (["out", "retval"], ctypes.POINTER(ctypes.c_void_p), "out")),
            COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], ctypes.c_int, "flow"), (["in"], ctypes.c_int, "role"),
                      (["out", "retval"], ctypes.POINTER(ctypes.POINTER(IMMDevice)), "out")),
        ]

    comtypes.CoInitialize()
    enum = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator,
                                     comtypes.CLSCTX_INPROC_SERVER)
    dev = enum.GetDefaultAudioEndpoint(0, 1)                             # eRender, eMultimedia
    unk = dev.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)
    return unk.QueryInterface(IAudioEndpointVolume)


def volume(level: int | None = None, mute: bool | None = None) -> dict:
    """Read, or set, the speaker volume (0-100) and mute."""
    ep = _endpoint_volume()
    if level is not None:
        ep.SetMasterVolumeLevelScalar(max(0.0, min(1.0, level / 100.0)), None)
    if mute is not None:
        ep.SetMute(1 if mute else 0, None)
    return {"volume": round(ep.GetMasterVolumeLevelScalar() * 100), "muted": bool(ep.GetMute())}


MEDIA_KEYS = {"play_pause": "play_pause", "next": "next_track", "previous": "prev_track", "stop": "stop_media"}


# ----------------------------------------------------------------------------- power
def lock() -> None:
    if not user32.LockWorkStation():
        raise OSError("LockWorkStation failed")


def display_off() -> None:
    res = ULONG_PTR()
    user32.SendMessageTimeoutW(W.HWND(0xFFFF), 0x0112, 0xF170, 2, 0x0002, 1000, ctypes.byref(res))


def sleep_pc() -> None:
    ctypes.windll.powrprof.SetSuspendState(False, False, False)


# ----------------------------------------------------------------------------- apps
APPS_CACHE = Path(__file__).resolve().parent.parent / "state" / "start_apps.json"


def start_apps(refresh: bool = False) -> list[dict]:
    """Installed apps from the Start menu ({name, id}), cached for a day (Get-StartApps takes ~1 s)."""
    try:
        if not refresh and time.time() - APPS_CACHE.stat().st_mtime < 86400:
            return json.loads(APPS_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                        "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                       capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
    try:
        data = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
    except ValueError:
        data = []
    apps = [{"name": a.get("Name") or "", "id": a.get("AppID") or ""} for a in
            (data if isinstance(data, list) else [data]) if a.get("AppID")]
    if apps:
        APPS_CACHE.parent.mkdir(parents=True, exist_ok=True)
        APPS_CACHE.write_text(json.dumps(apps, ensure_ascii=False), encoding="utf-8")
    return apps


def find_app(name: str) -> dict | None:
    q = name.lower().strip()
    apps = start_apps()
    for test in (lambda a: a["name"].lower() == q, lambda a: a["name"].lower().startswith(q),
                 lambda a: q in a["name"].lower()):
        hits = [a for a in apps if test(a)]
        if hits:
            return min(hits, key=lambda a: len(a["name"]))
    return None


def open_target(target: str) -> str:
    """Open an installed app by name, or a file, folder, URL or protocol link (whatsapp:, ms-settings:)."""
    t = target.strip().strip('"')
    looks_like_path = (":" in t and (t[1:3] == ":\\" or t[1:3] == ":/")) or t.startswith(("\\\\", "%", "~"))
    is_link = "://" in t or (t.endswith(":") and t[:-1].isalpha()) or t.startswith(("ms-settings:", "mailto:"))
    if looks_like_path:
        p = os.path.expandvars(os.path.expanduser(t))
        if not os.path.exists(p):
            raise FileNotFoundError(p)
        os.startfile(p)
        return f"opened {p}"
    if is_link or "?" in t and ":" in t.split("?")[0]:
        os.startfile(t)
        return f"opened link {t}"
    app = find_app(t)
    if app:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['id']}"], creationflags=CREATE_NO_WINDOW)
        return f"started {app['name']}"
    os.startfile(t)                                                      # e.g. "notepad", "calc"
    return f"started {t}"


# ----------------------------------------------------------------------------- file search
def find_files(query: str, folder: str | None = None, limit: int = 25, content: bool = False) -> list[dict]:
    """Search files by name (or by content) with the Windows Search index: instant on indexed places
    (user folders, Start menu). Falls back to a time-boxed walk of `folder` or the user folder."""
    limit = max(1, min(int(limit), 200))
    try:
        hits = _search_index(query, folder, limit, content)
    except Exception:
        hits = []
    if hits or content:
        return hits
    # Not in the index (other drives, project folders): walk the folder, time-boxed.
    return _walk_search(query, folder or str(Path.home()), limit)


def _search_index(query: str, folder: str | None, limit: int, content: bool) -> list[dict]:
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    q = query.replace("'", "''")
    if content:
        where = f"FREETEXT('{q}')"
    else:
        words = [w.replace("%", "").replace("_", "[_]") for w in q.split() if w]
        where = " AND ".join(f"System.FileName LIKE '%{w}%'" for w in words) or "1=1"
    if folder:
        where += f" AND SCOPE='file:{Path(folder).as_posix()}'"
    sql = (f"SELECT TOP {limit} System.ItemPathDisplay, System.Size, System.DateModified, System.ItemType "
           f"FROM SYSTEMINDEX WHERE {where} AND System.ItemType <> 'Directory' ORDER BY System.DateModified DESC")
    conn = win32com.client.Dispatch("ADODB.Connection")
    conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
    try:
        rs = conn.Execute(sql)[0]
        out = []
        while not rs.EOF:
            path, size, modified = rs.Fields.Item(0).Value, rs.Fields.Item(1).Value, rs.Fields.Item(2).Value
            out.append({"path": path, "size": int(size or 0), "modified": str(modified)[:16]})
            rs.MoveNext()
        return out
    finally:
        conn.Close()


def _walk_search(query: str, root: str, limit: int, budget: float = 8.0) -> list[dict]:
    """Breadth-first (shallow files first), skipping dependency and cache folders, time-boxed."""
    from collections import deque
    words = [w.lower() for w in query.split() if w]
    out, deadline = [], time.time() + budget
    skip = {"node_modules", "AppData", "__pycache__", "$Recycle.Bin", "venv", "site-packages",
            "build", "dist", "target", "obj", "bin", "System Volume Information", "Windows"}
    todo = deque([os.path.normpath(root)])
    while todo and time.time() < deadline:
        folder = todo.popleft()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in skip and not e.name.startswith((".", "$")):
                        todo.append(e.path)
                elif all(w in e.name.lower() for w in words):
                    stt = e.stat()
                    out.append({"path": e.path, "size": stt.st_size,
                                "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(stt.st_mtime))})
                    if len(out) >= limit:
                        return out
            except OSError:
                continue
    return out

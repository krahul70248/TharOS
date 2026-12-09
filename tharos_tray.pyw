"""TharOS tray icon: lives under "Show hidden icons" on the taskbar.

Right-click: status, Start / Stop / Restart, Settings, logs and folders, Start with Windows, Quit.
Left-click: the settings window. Amber icon = running, grey = stopped.

Very light by design: the standard library only (ctypes -> Win32 Shell_NotifyIcon), no GUI toolkit,
one hidden window and a status check every few seconds on localhost (tharos/control.py).
The tray only controls TharOS: the bot runs in its own processes (tharos_bot.py), so closing the
tray doesn't stop the bot, and Quit stops both.

  pythonw tharos_tray.pyw              start the tray (and TharOS), open the settings window
  pythonw tharos_tray.pyw --autostart  at sign-in: tray + TharOS, no window
A second launch (e.g. the Start menu entry while the tray runs) just opens the settings window.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import app  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_NULL = 0x0002, 0x0010, 0x0111, 0x0000
WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0205, 0x007B
WM_APP = 0x8000
WM_TRAY, WM_REFRESH = WM_APP + 1, WM_APP + 2
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
SM_CXSMICON = 49
ERROR_ALREADY_EXISTS = 183


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                ("lpszClassName", w.LPCWSTR), ("hIconSm", w.HICON)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD), ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", w.HICON)]


def _proto(fn, res, *args):
    fn.restype, fn.argtypes = res, list(args)
    return fn


_proto(user32.DefWindowProcW, LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_proto(user32.RegisterClassExW, w.ATOM, ctypes.POINTER(WNDCLASSEXW))
_proto(user32.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
       ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
_proto(user32.LoadImageW, w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
_proto(user32.CreatePopupMenu, w.HMENU)
_proto(user32.AppendMenuW, w.BOOL, w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
_proto(user32.SetMenuDefaultItem, w.BOOL, w.HMENU, w.UINT, w.UINT)
_proto(user32.TrackPopupMenu, ctypes.c_int, w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
       w.HWND, w.LPVOID)
_proto(user32.DestroyMenu, w.BOOL, w.HMENU)
_proto(user32.GetCursorPos, w.BOOL, ctypes.POINTER(w.POINT))
_proto(user32.SetForegroundWindow, w.BOOL, w.HWND)
_proto(user32.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_proto(user32.GetMessageW, w.BOOL, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
_proto(user32.TranslateMessage, w.BOOL, ctypes.POINTER(w.MSG))
_proto(user32.DispatchMessageW, LRESULT, ctypes.POINTER(w.MSG))
_proto(user32.PostQuitMessage, None, ctypes.c_int)
_proto(user32.DestroyWindow, w.BOOL, w.HWND)
_proto(user32.RegisterWindowMessageW, w.UINT, w.LPCWSTR)
_proto(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_proto(user32.MessageBoxW, ctypes.c_int, w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
_proto(shell32.Shell_NotifyIconW, w.BOOL, w.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_proto(kernel32.GetModuleHandleW, w.HMODULE, w.LPCWSTR)
_proto(kernel32.CreateMutexW, w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
_proto(kernel32.GetCurrentProcess, w.HANDLE)
_proto(kernel32.SetProcessWorkingSetSize, w.BOOL, w.HANDLE, ctypes.c_size_t, ctypes.c_size_t)


def trim_memory() -> None:
    """Give idle pages back to Windows: the tray mostly sleeps, so it shouldn't hold RAM."""
    kernel32.SetProcessWorkingSetSize(kernel32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))

# Menu command ids
ID_START, ID_STOP, ID_RESTART, ID_SETTINGS, ID_LOGS, ID_INBOX, ID_FOLDER, ID_AUTOSTART, ID_QUIT = range(1, 10)


def fmt_age(sec: float) -> str:
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m"
    if sec < 86400:
        return f"{sec // 3600}h {sec % 3600 // 60}m"
    return f"{sec // 86400}d {sec % 86400 // 3600}h"


def describe(st: dict) -> str:
    s = st.get("state")
    if s == "running":
        out = f"Running · {fmt_age(st.get('uptime', 0))}"
        if st.get("take"):
            out += f" · controlling {st['take']}"
        elif st.get("busy"):
            out += " · working on a job"
        return out
    return {"starting": "Starting…", "legacy": "Running (restart to finish updating)",
            "stopped": "Stopped"}.get(s, s or "?")


class Tray:
    def __init__(self, start_bot: bool, open_window: bool):
        self.status: dict = {"state": "stopped"}
        self.busy = ""                         # "Starting…" / "Stopping…" while an action runs
        self.wake = threading.Event()
        self.hinst = kernel32.GetModuleHandleW(None)
        size = user32.GetSystemMetrics(SM_CXSMICON) or 16
        self.icons = {k: user32.LoadImageW(None, str(p), IMAGE_ICON, size, size, LR_LOADFROMFILE)
                      for k, p in (("on", app.TRAY_ON), ("off", app.TRAY_OFF))}
        # Set before the window exists: Windows calls the window procedure during CreateWindowExW.
        self.msg_taskbar = user32.RegisterWindowMessageW("TaskbarCreated")   # Explorer restarted
        self.nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), uID=1,
                                   uFlags=NIF_MESSAGE | NIF_ICON | NIF_TIP, uCallbackMessage=WM_TRAY)
        self._wndproc = WNDPROC(self._proc)   # keep a reference: ctypes callbacks must stay alive
        wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=self._wndproc,
                         hInstance=self.hinst, lpszClassName="TharOSTray")
        user32.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, "TharOSTray", "TharOS", 0, 0, 0, 0, 0, None, None, self.hinst, None)
        if not self.hwnd:
            raise OSError(f"CreateWindowExW failed ({ctypes.get_last_error()})")
        self.nid.hWnd = self.hwnd
        self._apply(add=True)
        threading.Thread(target=self._poll, name="status", daemon=True).start()
        if start_bot:
            self._run("Starting…", app.start)
        if open_window:
            app.open_settings()

    # ---- icon
    def _apply(self, add: bool = False) -> None:
        on = self.status.get("state") in ("running", "starting", "legacy")
        self.nid.hIcon = self.icons["on" if on else "off"]
        tip = f"TharOS {app.__version__} · {self.busy or describe(self.status)}"
        self.nid.szTip = tip[:127]
        shell32.Shell_NotifyIconW(NIM_ADD if add else NIM_MODIFY, ctypes.byref(self.nid))

    def _poll(self) -> None:
        last, checks = None, 0
        while True:
            checks += 1
            if checks in (3, 15) or checks % 900 == 0:      # after start-up, then about hourly
                trim_memory()
            try:
                st = app.status()
            except Exception:
                st = {"state": "stopped"}
            key = (st.get("state"), st.get("take"), st.get("busy"), int(st.get("uptime", 0)) // 60)
            if key != last:
                last = key
                self.status = st
                user32.PostMessageW(self.hwnd, WM_REFRESH, 0, 0)
            self.wake.wait(4)
            self.wake.clear()

    def _run(self, label: str, fn) -> None:
        """Run a start/stop action off the window thread; the tooltip shows it meanwhile."""
        def go():
            self.busy = label
            user32.PostMessageW(self.hwnd, WM_REFRESH, 0, 0)
            try:
                fn()
            except Exception as e:
                user32.MessageBoxW(None, f"{label.rstrip('…')} failed:\n{e}", "TharOS", 0x10)
            finally:
                time.sleep(1.0)
                self.busy = ""
                self.wake.set()
        threading.Thread(target=go, daemon=True).start()

    # ---- menu
    def _menu(self) -> None:
        st = self.status.get("state")
        running = st in ("running", "starting", "legacy")
        m = user32.CreatePopupMenu()
        add = lambda flags, cid, text: user32.AppendMenuW(m, flags, cid, text)  # noqa: E731
        add(MF_GRAYED, 0, f"TharOS {app.__version__}  ·  {self.busy or describe(self.status)}")
        add(MF_SEPARATOR, 0, None)
        if running:
            add(MF_GRAYED if self.busy else MF_STRING, ID_STOP, "Stop TharOS")
            add(MF_GRAYED if self.busy else MF_STRING, ID_RESTART, "Restart")
        else:
            add(MF_GRAYED if self.busy else MF_STRING, ID_START, "Start TharOS")
        add(MF_SEPARATOR, 0, None)
        add(MF_STRING, ID_SETTINGS, "Settings…")
        add(MF_STRING, ID_LOGS, "Open logs")
        add(MF_STRING, ID_INBOX, "Open received files")
        add(MF_STRING, ID_FOLDER, "Open TharOS folder")
        add(MF_SEPARATOR, 0, None)
        add(MF_CHECKED if app.autostart_enabled() else MF_STRING, ID_AUTOSTART, "Start with Windows")
        add(MF_SEPARATOR, 0, None)
        add(MF_STRING, ID_QUIT, "Quit TharOS")
        user32.SetMenuDefaultItem(m, ID_SETTINGS, 0)
        pt = w.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)   # so the menu closes when you click elsewhere
        cmd = user32.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(m)
        if cmd:
            self._command(cmd)
        trim_memory()

    def _command(self, cmd: int) -> None:
        if cmd == ID_START:
            self._run("Starting…", app.start)
        elif cmd == ID_STOP:
            self._run("Stopping…", app.stop)
        elif cmd == ID_RESTART:
            self._run("Restarting…", app.restart)
        elif cmd == ID_SETTINGS:
            app.open_settings()
        elif cmd == ID_LOGS:
            app.open_path(app.LOG_DIR / "tharos.log" if (app.LOG_DIR / "tharos.log").exists() else app.LOG_DIR)
        elif cmd == ID_INBOX:
            app.open_path(app.INBOX_DIR)
        elif cmd == ID_FOLDER:
            app.open_path(app.ROOT)
        elif cmd == ID_AUTOSTART:
            app.set_autostart(not app.autostart_enabled())
        elif cmd == ID_QUIT:
            def quit_all():
                app.stop()
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            self._run("Stopping…", quit_all)

    # ---- window procedure
    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            return self._handle(hwnd, msg, wparam, lparam)
        except Exception:                      # never return garbage to Windows from a callback
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _handle(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            ev = lparam & 0xFFFF
            if ev == WM_LBUTTONUP:
                app.open_settings()
            elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._menu()
            return 0
        if msg == WM_REFRESH:
            self._apply()
            return 0
        if msg == self.msg_taskbar:
            self._apply(add=True)
            return 0
        if msg == WM_CLOSE:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def loop(self) -> None:
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def _dark_menus() -> None:
    """Follow the Windows dark/light setting in the tray menu (uxtheme, undocumented; harmless if absent)."""
    try:
        ux = ctypes.WinDLL("uxtheme")
        ux[135](1)          # SetPreferredAppMode(AllowDark)
        ux[136]()           # FlushMenuThemes
    except Exception:
        pass


def main() -> int:
    autostart = "--autostart" in sys.argv
    mutex = kernel32.CreateMutexW(None, False, "Local\\TharOS.Tray")
    if mutex and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        if not autostart:
            app.open_settings()                # the tray already runs: show the window instead
        return 0
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor v2
    except Exception:
        pass
    app.set_app_id()
    _dark_menus()
    tray = Tray(start_bot="--no-start" not in sys.argv, open_window=not autostart)
    tray.loop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

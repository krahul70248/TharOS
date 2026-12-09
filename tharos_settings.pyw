"""TharOS settings: a small window for the .env settings and Start / Stop.

Opened from the tray icon (left-click or Settings…) or the Start menu. Standard library only
(tkinter), and it runs only while the window is open, so it costs nothing in the background.
"""
from __future__ import annotations

import ctypes
import json
import re
import sys
import threading
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tharos import app  # noqa: E402
from tharos.config import PERMISSION_MODES  # noqa: E402

TITLE = "TharOS Settings"
AMBER, INK, MUTED, GREEN, RED = "#d97706", "#111827", "#6b7280", "#16a34a", "#9ca3af"
MODELS = ("", "claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "sonnet", "opus", "haiku")
# Folder settings that default to the TharOS folder when empty (see tharos/config.py).
AUTO_FOLDER = {"DEFAULT_CWD": app.ROOT.as_posix(), "PROJECTS_ROOT": app.ROOT.as_posix()}


def _same_dir(a: str, b: str) -> bool:
    return a.replace("\\", "/").rstrip("/").lower() == b.replace("\\", "/").rstrip("/").lower()
EFFORTS = ("", "low", "medium", "high", "xhigh", "max")


def describe(st: dict) -> tuple[str, str]:
    s = st.get("state")
    if s == "running":
        up = int(st.get("uptime", 0))
        age = f"{up // 3600}h {up % 3600 // 60}m" if up >= 3600 else f"{up // 60}m" if up >= 60 else f"{up}s"
        extra = f" · controlling {st['take']}" if st.get("take") else (" · working on a job" if st.get("busy") else "")
        if st.get("paired") is False:
            extra += " · waiting for /pair"
        return f"Running · {age}{extra}", GREEN
    if s == "starting":
        return "Starting…", AMBER
    if s == "legacy":
        return "Running (an older start: Restart to apply updates)", AMBER
    return "Stopped", RED


class Settings:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.env = app.read_env()
        self.state = "stopped"
        self.busy = False
        root.title(TITLE)
        root.resizable(False, False)
        try:
            root.iconbitmap(default=str(app.ICON))
        except tk.TclError:
            pass
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Head.TLabel", font=("Segoe UI Semibold", 15), foreground=INK)
        style.configure("Ver.TLabel", font=("Segoe UI", 9), foreground=MUTED)
        style.configure("Sec.TLabel", font=("Segoe UI Semibold", 10), foreground=INK)
        style.configure("Hint.TLabel", font=("Segoe UI", 8), foreground=MUTED)
        style.configure("Accent.TButton", font=("Segoe UI Semibold", 9))

        outer = ttk.Frame(root, padding=(18, 14, 18, 14))
        outer.grid(sticky="nsew")
        outer.columnconfigure(1, weight=1)

        # ---- header: logo, name, status, start/stop
        head = ttk.Frame(outer)
        head.grid(row=0, column=0, columnspan=3, sticky="ew")
        head.columnconfigure(1, weight=1)
        self.logo = None
        try:
            self.logo = tk.PhotoImage(file=str(app.ROOT / "assets" / "tharos.png")).subsample(5, 5)
            ttk.Label(head, image=self.logo).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        except tk.TclError:
            pass
        title = ttk.Frame(head)
        title.grid(row=0, column=1, sticky="w")
        ttk.Label(title, text="TharOS", style="Head.TLabel").pack(side="left")
        ttk.Label(title, text=f"  v{app.__version__}", style="Ver.TLabel").pack(side="left", pady=(6, 0))
        line = ttk.Frame(head)
        line.grid(row=1, column=1, sticky="w")
        self.dot = tk.Canvas(line, width=10, height=10, highlightthickness=0, bg=root.cget("bg"))
        self.dot_id = self.dot.create_oval(1, 1, 9, 9, fill=RED, outline="")
        self.dot.pack(side="left", padx=(0, 6))
        self.status_var = tk.StringVar(value="Checking…")
        ttk.Label(line, textvariable=self.status_var, style="Ver.TLabel").pack(side="left")
        btns = ttk.Frame(head)
        btns.grid(row=0, column=2, rowspan=2, sticky="e")
        self.start_btn = ttk.Button(btns, text="Start", width=9, style="Accent.TButton", command=self.toggle)
        self.start_btn.pack(side="left")
        self.restart_btn = ttk.Button(btns, text="Restart", width=9, command=lambda: self.action(app.restart))
        self.restart_btn.pack(side="left", padx=(6, 0))
        ttk.Separator(outer).grid(row=1, column=0, columnspan=3, sticky="ew", pady=12)

        # ---- fields
        self.vars: dict[str, tk.Variable] = {}
        r = 2
        r = self.section(outer, r, "Telegram")
        tok = self.entry(outer, r, "Bot token", "TELEGRAM_BOT_TOKEN", show="•")
        side = ttk.Frame(outer)
        side.grid(row=r, column=2, sticky="w", padx=(6, 0))
        self.show_tok = tk.BooleanVar(value=False)
        ttk.Checkbutton(side, text="Show", variable=self.show_tok,
                        command=lambda: tok.configure(show="" if self.show_tok.get() else "•")).pack(side="left")
        ttk.Button(side, text="Check", width=7, command=self.check_token).pack(side="left", padx=(4, 0))
        r += 1
        self.tok_hint = tk.StringVar(value="From @BotFather. Only this PC sees it.")
        ttk.Label(outer, textvariable=self.tok_hint, style="Hint.TLabel").grid(row=r, column=1, columnspan=2, sticky="w")
        r += 1
        self.entry(outer, r, "Owner chat id", "OWNER_CHAT_ID", width=18)
        ttk.Label(outer, text="Set by /pair", style="Hint.TLabel").grid(row=r, column=2, sticky="w", padx=(6, 0))
        r += 1
        self.entry(outer, r, "PC name", "HOST_LABEL", width=18)
        r += 1

        r = self.section(outer, r, "Claude")
        self.entry(outer, r, "Start folder", "DEFAULT_CWD")
        ttk.Button(outer, text="Browse…", width=9, command=lambda: self.browse("DEFAULT_CWD")).grid(
            row=r, column=2, sticky="w", padx=(6, 0))
        r += 1
        self.entry(outer, r, "Projects folder", "PROJECTS_ROOT")
        ttk.Button(outer, text="Browse…", width=9, command=lambda: self.browse("PROJECTS_ROOT")).grid(
            row=r, column=2, sticky="w", padx=(6, 0))
        r += 1
        ttk.Label(outer, text="Both default to the TharOS folder. /cd in Telegram changes it for a while.",
                  style="Hint.TLabel").grid(row=r, column=1, columnspan=2, sticky="w")
        r += 1
        self.combo(outer, r, "Permission mode", "PERMISSION_MODE", PERMISSION_MODES, "auto", readonly=True)
        r += 1
        row = ttk.Frame(outer)
        row.grid(row=r, column=1, columnspan=2, sticky="w", pady=3)
        ttk.Label(outer, text="Model / effort").grid(row=r, column=0, sticky="w", pady=3)
        for key, vals in (("CLAUDE_MODEL", MODELS), ("CLAUDE_EFFORT", EFFORTS)):
            v = tk.StringVar(value=self.env.get(key, ""))
            self.vars[key] = v
            ttk.Combobox(row, textvariable=v, values=vals, width=12).pack(side="left", padx=(0, 6))
        ttk.Label(row, text="TharOS jobs only · empty = Claude Code default", style="Hint.TLabel").pack(side="left")
        r += 1

        r = self.section(outer, r, "This PC")
        self.autostart = tk.BooleanVar(value=app.autostart_enabled())
        ttk.Checkbutton(outer, text="Start TharOS when I sign in to Windows", variable=self.autostart).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=2)
        r += 1
        for key, text, default in (("KEEP_AWAKE", "Keep the PC awake while TharOS runs", "1"),
                                   ("THAROS_SESSION_BRIEF", "Tell Claude sessions about TharOS (send files to Telegram)", "1"),
                                   ("NOTIFY_IDLE", "Alert when Claude is idle waiting for input", "0")):
            v = tk.BooleanVar(value=self.env.get(key, default).strip() == "1")
            self.vars[key] = v
            ttk.Checkbutton(outer, text=text, variable=v).grid(row=r, column=0, columnspan=3, sticky="w", pady=2)
            r += 1

        # ---- footer
        ttk.Separator(outer).grid(row=r, column=0, columnspan=3, sticky="ew", pady=(12, 10))
        r += 1
        foot = ttk.Frame(outer)
        foot.grid(row=r, column=0, columnspan=3, sticky="ew")
        ttk.Button(foot, text="Logs", width=7, command=lambda: app.open_path(app.LOG_DIR)).pack(side="left")
        ttk.Button(foot, text="Folder", width=7, command=lambda: app.open_path(app.ROOT)).pack(side="left", padx=(6, 0))
        ttk.Button(foot, text="Close", width=9, command=root.destroy).pack(side="right")
        ttk.Button(foot, text="Save", width=9, style="Accent.TButton", command=self.save).pack(side="right", padx=(0, 6))
        root.bind("<Escape>", lambda _e: root.destroy())
        self.refresh()

    # ---- building blocks
    def section(self, parent, r: int, text: str) -> int:
        ttk.Label(parent, text=text, style="Sec.TLabel").grid(row=r, column=0, columnspan=3, sticky="w",
                                                              pady=(8 if r > 2 else 0, 4))
        return r + 1

    def entry(self, parent, r: int, label: str, key: str, show: str = "", width: int = 40) -> ttk.Entry:
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 12))
        val = self.env.get(key, "")
        if val.startswith("<"):                # placeholder from .env.example
            val = ""
        if key in AUTO_FOLDER and not val:     # empty = automatic: show the folder it resolves to
            val = AUTO_FOLDER[key]
        v = tk.StringVar(value=val)
        self.vars[key] = v
        e = ttk.Entry(parent, textvariable=v, show=show, width=width)
        e.grid(row=r, column=1, sticky="ew" if width >= 40 else "w", pady=3)
        return e

    def combo(self, parent, r, label, key, values, default, readonly=False):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 12))
        v = tk.StringVar(value=self.env.get(key, default) or default)
        self.vars[key] = v
        ttk.Combobox(parent, textvariable=v, values=values, width=18,
                     state="readonly" if readonly else "normal").grid(row=r, column=1, sticky="w", pady=3)

    def browse(self, key: str) -> None:
        d = filedialog.askdirectory(initialdir=self.vars[key].get() or "C:/", parent=self.root)
        if d:
            self.vars[key].set(d)

    # ---- status and start/stop (the checks run off the UI thread)
    def refresh(self) -> None:
        def work():
            try:
                st = app.status()
            except Exception:
                st = {"state": "stopped"}
            self.root.after(0, self.show_status, st)
        if not self.busy:
            threading.Thread(target=work, daemon=True).start()
        self.root.after(3000, self.refresh)

    def show_status(self, st: dict) -> None:
        if self.busy:
            return
        self.state = st.get("state", "stopped")
        text, color = describe(st)
        self.status_var.set(text)
        self.dot.itemconfigure(self.dot_id, fill=color)
        running = self.state != "stopped"
        self.start_btn.configure(text="Stop" if running else "Start", state="normal")
        self.restart_btn.configure(state="normal" if running else "disabled")

    def toggle(self) -> None:
        self.action(app.stop if self.state != "stopped" else app.start)

    def action(self, fn, label: str | None = None) -> None:
        label = label or {app.stop: "Stopping…", app.start: "Starting…", app.restart: "Restarting…"}.get(fn, "…")
        self.busy = True
        self.status_var.set(label)
        self.dot.itemconfigure(self.dot_id, fill=AMBER)
        self.start_btn.configure(state="disabled")
        self.restart_btn.configure(state="disabled")

        def work():
            err = None
            try:
                fn()
            except Exception as e:
                err = str(e)
            self.root.after(1500, self.done, err)
        threading.Thread(target=work, daemon=True).start()

    def done(self, err: str | None) -> None:
        self.busy = False
        if err:
            messagebox.showerror("TharOS", err, parent=self.root)

    # ---- token check (asks Telegram who the bot is)
    def check_token(self) -> None:
        token = self.vars["TELEGRAM_BOT_TOKEN"].get().strip()
        if not re.fullmatch(r"\d{5,}:[\w-]{30,}", token):
            self.tok_hint.set("That doesn't look like a bot token (digits:letters, from @BotFather).")
            return
        self.tok_hint.set("Checking with Telegram…")

        def work():
            try:
                with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=10) as r:
                    me = json.loads(r.read()).get("result") or {}
                msg = f"✓ Works: @{me.get('username', '?')} ({me.get('first_name', '')})"
            except Exception as e:
                msg = "✗ Telegram refused this token" if "401" in str(e) or "404" in str(e) else f"✗ {e}"
            self.root.after(0, self.tok_hint.set, msg)
        threading.Thread(target=work, daemon=True).start()

    # ---- save
    def save(self) -> None:
        vals = {}
        for key, v in self.vars.items():
            vals[key] = ("1" if v.get() else "0") if isinstance(v, tk.BooleanVar) else str(v.get()).strip()
            if key in AUTO_FOLDER and (not vals[key] or _same_dir(vals[key], AUTO_FOLDER[key])):
                vals[key] = ""                 # stays automatic
        owner = vals.get("OWNER_CHAT_ID", "")
        if owner and not owner.lstrip("-").isdigit():
            return messagebox.showerror("TharOS", "Owner chat id must be a number (or empty to pair again).",
                                        parent=self.root)
        if not vals.get("TELEGRAM_BOT_TOKEN"):
            return messagebox.showerror("TharOS", "The bot token is required.", parent=self.root)
        changed = any(vals[k] != self.env.get(k, "") for k in vals)
        try:
            if changed:
                app.write_env(vals)
            if self.autostart.get() != app.autostart_enabled():
                app.set_autostart(self.autostart.get())
        except OSError as e:
            return messagebox.showerror("TharOS", f"Couldn't save: {e}", parent=self.root)
        self.env = app.read_env()
        if changed and self.state != "stopped":
            if messagebox.askyesno("TharOS", "Saved. Restart TharOS now to use the new settings?", parent=self.root):
                self.action(app.restart)
        elif changed and self.state == "stopped":
            if messagebox.askyesno("TharOS", "Saved. Start TharOS now?", parent=self.root):
                self.action(app.start)
        else:
            self.status_var.set("Saved")


def bring_existing_to_front() -> bool:
    hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        return True
    return False


def main() -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel32.CreateMutexW(None, False, "Local\\TharOS.Settings")
    if mutex and ctypes.get_last_error() == 183 and bring_existing_to_front():
        return 0
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # crisp text on scaled displays
    except Exception:
        pass
    app.set_app_id()
    root = tk.Tk()
    Settings(root)
    root.update_idletasks()
    x = (root.winfo_screenwidth() - root.winfo_width()) // 2
    y = (root.winfo_screenheight() - root.winfo_height()) // 3
    root.geometry(f"+{x}+{y}")
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

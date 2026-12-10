"""PC-level tools: status, shell, screenshot, webcam snapshot, Claude session discovery."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .formatting import esc, fmt_duration

CREATE_NO_WINDOW = 0x08000000

try:
    import psutil  # optional but installed
except ImportError:  # pragma: no cover
    psutil = None


def _run(cmd: list[str], timeout: float = 10, cwd: str | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=cwd,
                           creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
        return r.returncode, out
    except subprocess.TimeoutExpired:
        return -1, f"(timed out after {timeout:.0f}s)"
    except FileNotFoundError as e:
        return -1, str(e)


def gpu_status() -> str | None:
    code, out = _run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                      "--format=csv,noheader,nounits"], timeout=6)
    if code != 0 or not out.strip():
        return None
    lines = []
    for row in out.strip().splitlines():
        try:
            name, util, used, total, temp = [x.strip() for x in row.split(",")]
            lines.append(f"🎮 {esc(name)} · {util}% · {int(used)/1024:.1f}/{int(total)/1024:.1f} GB · {temp}°C")
        except ValueError:
            continue
    return "\n".join(lines) or None


def system_status(host: str) -> str:
    if psutil is None:
        return f"🖥 <b>{esc(host)}</b> (install psutil for details)"
    up = time.time() - psutil.boot_time()
    cpu = psutil.cpu_percent(interval=0.5)
    vm = psutil.virtual_memory()
    lines = [f"🖥 <b>{esc(host)}</b> · up {fmt_duration(up)}",
             f"⚙️ CPU {cpu:.0f}% · RAM {vm.used/1e9:.1f}/{vm.total/1e9:.1f} GB ({vm.percent:.0f}%)"]
    disks = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        try:
            du = psutil.disk_usage(part.mountpoint)
            disks.append(f"{part.device.rstrip(chr(92))} {du.free/1e9:.0f} GB free")
        except OSError:
            continue
    if disks:
        lines.append("💾 " + " · ".join(disks))
    gpu = gpu_status()
    if gpu:
        lines.append(gpu)
    bat = psutil.sensors_battery()
    if bat:
        lines.append(f"🔋 {bat.percent:.0f}% {'(plugged in)' if bat.power_plugged else '(ON BATTERY)'}")
    n_claude = sum(1 for p in psutil.process_iter(["name"]) if (p.info.get("name") or "").lower().startswith("claude"))
    lines.append(f"🤖 Claude processes running: {n_claude}")
    return "\n".join(lines)


def run_shell(command: str, cwd: str, timeout: float = 180) -> tuple[int, str]:
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "
          + command + " 2>&1 | Out-String -Width 160")
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                timeout=timeout, cwd=cwd)


_SCREENSHOT_PS = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public class TharDpi { [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }'
[TharDpi]::SetProcessDPIAware() | Out-Null
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$bmp.Save('__OUT__', [System.Drawing.Imaging.ImageFormat]::Jpeg)
$g.Dispose(); $bmp.Dispose()
"""


def screenshot(out_path: Path) -> tuple[bool, str]:
    """All monitors as a JPEG: in-process (mss + Pillow, ~0.2 s), else PowerShell (~2.5 s)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from . import winctl
        winctl.screenshot_file(out_path)
        return True, ""
    except Exception:
        pass
    script = _SCREENSHOT_PS.replace("__OUT__", str(out_path).replace("'", "''"))
    code, out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=30)
    return out_path.exists(), out


def transcribe(audio: Path, timeout: float = 300) -> tuple[bool, str]:
    """Voice note -> text with tharos_transcribe.py (offline faster-whisper). Returns (ok, text or error)."""
    root = Path(__file__).resolve().parent.parent
    exe = Path(sys.executable)
    py = exe.with_name("python.exe") if exe.with_name("python.exe").exists() else exe
    env = dict(os.environ, PYTHONWARNINGS="ignore", PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run([str(py), str(root / "tharos_transcribe.py"), str(audio)], capture_output=True,
                           timeout=timeout, cwd=str(root), env=env, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return False, f"transcription timed out after {timeout:.0f}s"
    except OSError as e:
        return False, str(e)
    out = (r.stdout or b"").decode("utf-8", "replace").strip()
    if r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        return False, (err[-1] if err else f"exit code {r.returncode}")
    return True, " ".join(out.split())


def list_cameras() -> list[tuple[str, str]]:
    """Video capture devices as (friendly name, unique DirectShow id), via ffmpeg. Empty if none/no ffmpeg."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return []
    _, out = _run([ff, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], timeout=15)
    cams: list[tuple[str, str]] = []
    pending: str | None = None
    for line in out.splitlines():
        m = re.search(r'\]\s+"(.+)" \((\w+)\)\s*$', line)
        if m:
            pending = m.group(1) if m.group(2) == "video" else None
            continue
        m = re.search(r'Alternative name "(.+)"', line)
        if m and pending:
            cams.append((pending, m.group(1)))
            pending = None
    return cams


def camera_snapshot(out_path: Path, device_id: str, warmup: float = 1.5) -> tuple[bool, str, float | None]:
    """Grab one webcam frame after `warmup` seconds (lets auto-exposure settle).

    Returns (ok, ffmpeg log, mean brightness 0-255 or None)."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return False, "ffmpeg not found on PATH", None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.unlink(missing_ok=True)
    _, out = _run([ff, "-hide_banner", "-loglevel", "info", "-f", "dshow", "-rtbufsize", "64M",
                   "-i", f"video={device_id}", "-ss", str(warmup), "-frames:v", "1",
                   "-vf", "signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                   "-q:v", "3", "-y", str(out_path)], timeout=30)
    vals = re.findall(r"YAVG=([\d.]+)", out)
    ok = out_path.exists() and out_path.stat().st_size > 0
    return ok, out, (float(vals[-1]) if vals else None)


def _first_user_text(entry: dict) -> str | None:
    msg = entry.get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if not texts:
            return None
        text = " ".join(texts)
    else:
        return None
    text = text.strip()
    if not text or text.startswith("<") or entry.get("isMeta"):
        return None
    return " ".join(text.split())


def recent_sessions(limit: int = 10) -> list[dict]:
    """Most recently active Claude Code sessions on this PC (any project, terminal or bot)."""
    base = Path.home() / ".claude" / "projects"
    files = sorted(base.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    out = []
    for f in files:
        info = {"id": f.stem, "mtime": f.stat().st_mtime, "cwd": None, "title": None}
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh):
                    if i > 400 or (info["cwd"] and info["title"]):
                        break
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not info["cwd"] and entry.get("cwd"):
                        info["cwd"] = entry["cwd"]
                    if entry.get("type") in ("custom-title", "summary") and (entry.get("customTitle") or entry.get("summary")):
                        info["title"] = entry.get("customTitle") or entry.get("summary")
                    if not info["title"] and entry.get("type") == "user":
                        t = _first_user_text(entry)
                        if t:
                            info["title"] = t[:70]
        except OSError:
            continue
        out.append(info)
    return out


def keep_awake(enable: bool = True) -> None:
    """Prevent Windows from sleeping while the daemon runs (display may still turn off)."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if enable else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass

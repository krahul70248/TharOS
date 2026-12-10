"""PC health alerts: low disk, sustained memory pressure, power cut / back, low battery, and
"the PC restarted" (saying whether Windows logged an unexpected shutdown).

The bot calls beat() and check() once a minute; startup_report() once when it starts. Each alert is
throttled per condition, and re-arms once the condition clears, so a full disk is reported once,
not every minute.
"""
from __future__ import annotations

import re
import subprocess
import time

from .config import STATE_DIR
from .filelock import read_json, write_json

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

PATH = STATE_DIR / "health.json"
CREATE_NO_WINDOW = 0x08000000
DISK_MIN_PCT, DISK_PCT_UNDER_GB, DISK_MIN_GB = 5.0, 20.0, 1.0   # <5% (and <20 GB), or <1 GB at all
RAM_PCT, RAM_MINUTES = 93.0, 3


def _fmt_t(ts: float) -> str:
    lt = time.localtime(ts)
    same_day = time.strftime("%Y-%m-%d", lt) == time.strftime("%Y-%m-%d")
    return time.strftime("%H:%M" if same_day else "%a %d %b %H:%M", lt)


def _dur(secs: float) -> str:
    m = int(secs // 60)
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m} min"


def boot_time() -> float:
    if psutil is not None:
        return float(psutil.boot_time())
    import ctypes
    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    return time.time() - ctypes.windll.kernel32.GetTickCount64() / 1000.0


def last_unexpected_shutdown() -> float | None:
    """When Windows last logged an unexpected shutdown (Kernel-Power 41 or EventLog 6008), or None."""
    try:
        r = subprocess.run(["wevtutil", "qe", "System", "/q:*[System[(EventID=41 or EventID=6008)]]",
                            "/c:1", "/rd:true", "/f:xml"], capture_output=True, timeout=15,
                           creationflags=CREATE_NO_WINDOW)
        m = re.search(r"SystemTime=['\"](\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", r.stdout.decode("utf-8", "replace"))
        if m:
            import calendar
            return float(calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")))   # it's UTC
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


class Health:
    def __init__(self):
        self.data = read_json(PATH, {})
        if not isinstance(self.data, dict):
            self.data = {}
        self.data.setdefault("alerts", {})
        self.ram_high = 0
        self.last_save = 0.0

    def _save(self) -> None:
        try:
            write_json(PATH, self.data)
        except OSError:
            pass

    def beat(self) -> None:
        self.data["heartbeat"] = time.time()
        self.data["boot"] = boot_time()
        if time.time() - self.last_save >= 55:
            self.last_save = time.time()
            self._save()

    def startup_report(self) -> str | None:
        """Said once when the bot starts: a reboot since TharOS last ran, or a long gap (sleep, stopped)."""
        prev_boot, beat = self.data.get("boot"), self.data.get("heartbeat")
        boot = boot_time()
        msg = None
        if prev_boot and beat and abs(boot - prev_boot) > 120:
            msg = f"🔄 <b>The PC restarted</b>: on since {_fmt_t(boot)}, last seen running {_fmt_t(beat)}"
            bad = last_unexpected_shutdown()
            if bad and bad >= beat - 120:
                msg += ("\n⚠️ Windows logged an <b>unexpected shutdown</b> (power cut, crash, or held power "
                        f"button) around {_fmt_t(bad)}.")
            elif boot - beat > 60:
                msg += f" (off for about {_dur(boot - beat)})."
            else:
                msg += "."
        elif beat and time.time() - beat > 30 * 60:
            msg = (f"💤 Back after {_dur(time.time() - beat)} (last seen {_fmt_t(beat)}): the PC was asleep, "
                   "or TharOS was stopped.")
        self.last_save = 0                      # write the new boot and heartbeat now
        self.beat()
        return msg

    def _alert(self, key: str, every_h: float) -> bool:
        last = self.data["alerts"].get(key, 0)
        if time.time() - last < every_h * 3600:
            return False
        self.data["alerts"][key] = time.time()
        self._save()
        return True

    def _clear(self, key: str) -> None:
        if self.data["alerts"].pop(key, None) is not None:
            self._save()

    def check(self) -> list[str]:
        if psutil is None:
            return []
        out: list[str] = []
        # disks
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts or not part.fstype or "removable" in part.opts:
                continue
            try:
                du = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            free_gb, free_pct = du.free / 1e9, 100 - du.percent
            key = "disk:" + part.device.rstrip("\\")
            if (free_pct < DISK_MIN_PCT and free_gb < DISK_PCT_UNDER_GB) or free_gb < DISK_MIN_GB:
                if self._alert(key, 24):
                    out.append(f"💾 <b>Disk {part.device.rstrip(chr(92))} is almost full</b>: "
                               f"{free_gb:.1f} GB free ({free_pct:.0f}%).")
            elif free_pct > DISK_MIN_PCT * 1.5 or free_gb > DISK_PCT_UNDER_GB * 1.5:
                self._clear(key)
        # memory, sustained
        vm = psutil.virtual_memory()
        self.ram_high = self.ram_high + 1 if vm.percent >= RAM_PCT else 0
        if self.ram_high >= RAM_MINUTES and self._alert("ram", 2):
            top = []
            for p in psutil.process_iter(["name", "memory_info"]):
                try:
                    top.append((p.info["memory_info"].rss, p.info["name"]))
                except (TypeError, AttributeError):
                    continue
            top.sort(reverse=True)
            names = ", ".join(f"{n} {r / 1e9:.1f} GB" for r, n in top[:3])
            out.append(f"🧠 <b>Memory has been at {vm.percent:.0f}% for {RAM_MINUTES}+ min</b>. Biggest: {names}")
        elif vm.percent < RAM_PCT - 8:
            self._clear("ram")
        # power and battery
        bat = psutil.sensors_battery()
        if bat is not None:
            was = self.data.get("plugged")
            if was is not None and was != bat.power_plugged:
                if bat.power_plugged:
                    out.append(f"🔌 <b>Power is back</b>: charging, battery {bat.percent:.0f}%.")
                    self._clear("battery_low")
                    self._clear("battery_critical")
                else:
                    left = (f", about {_dur(bat.secsleft)} left" if isinstance(bat.secsleft, int)
                            and 0 < bat.secsleft < 10 ** 6 else "")
                    out.append(f"🔋 <b>Running on battery</b> (power cut or unplugged): {bat.percent:.0f}%{left}.")
            self.data["plugged"] = bat.power_plugged
            if not bat.power_plugged:
                if bat.percent <= 10 and self._alert("battery_critical", 24):
                    out.append(f"🪫 <b>Battery critical: {bat.percent:.0f}%</b>. The PC will shut down soon.")
                elif bat.percent <= 20 and self._alert("battery_low", 24):
                    out.append(f"🪫 Battery low: {bat.percent:.0f}% and not charging.")
        return out

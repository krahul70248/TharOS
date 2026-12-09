"""Make TharOS's own launchers, so Task Manager shows "TharOS" (with its icon) instead of "Python".

Task Manager names a process by the File description in its .exe, and TharOS runs on pythonw.exe.
This writes copies of pythonw.exe into Python's own folder (they need its python3xx.dll and
standard library next to them), with TharOS's name, version and icon in place of Python's:
  TharOS.exe       the tray icon and the settings window        "TharOS"
  TharOS Bot.exe   the bot and its supervisor (background)      "TharOS Bot"
They behave exactly like pythonw.exe. Python's code signature is removed from the copies (editing
the resources would break it anyway). Run again after a Python update; the installer does that.
  python scripts/make_exe.py             build (or rebuild) them
  python scripts/make_exe.py --remove    delete them
"""
from __future__ import annotations

import ctypes
import shutil
import struct
import sys
from ctypes import wintypes as w
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tharos import __version__  # noqa: E402

PY_DIR = Path(sys.base_prefix)
ICON = ROOT / "assets" / "tharos.ico"
LAUNCHERS = {"TharOS.exe": "TharOS", "TharOS Bot.exe": "TharOS Bot"}
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
LANG = 1033

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.BeginUpdateResourceW.restype = w.HANDLE
k32.BeginUpdateResourceW.argtypes = [w.LPCWSTR, w.BOOL]
k32.UpdateResourceW.restype = w.BOOL
k32.UpdateResourceW.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, w.WORD, ctypes.c_void_p, w.DWORD]
k32.EndUpdateResourceW.restype = w.BOOL
k32.EndUpdateResourceW.argtypes = [w.HANDLE, w.BOOL]


# --------------------------------------------------------------------------- version resource

def _node(key: str, value: bytes = b"", children: list[bytes] = (), text: bool = False) -> bytes:
    """One VS_VERSIONINFO-style block: header, key, DWORD padding, value, padded children."""
    pad = lambda b: b + b"\0" * (-len(b) % 4)  # noqa: E731
    head_key = pad(struct.pack("<HHH", 0, 0, 0) + (key + "\0").encode("utf-16-le"))
    body = head_key + pad(value) + b"".join(pad(c) for c in children)
    value_len = len(value) // 2 if text else len(value)
    body = struct.pack("<HHH", len(body), value_len, 1 if text else 0) + body[6:]
    return body


def version_resource(description: str, filename: str) -> bytes:
    nums = [int(x) for x in (__version__.split(".") + ["0", "0", "0"])[:4]]
    ms, ls = (nums[0] << 16) | nums[1], (nums[2] << 16) | nums[3]
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x00010000, ms, ls, ms, ls, 0x3F, 0, 0x00040004, 1, 0, 0, 0)
    strings = {"CompanyName": "TharOS", "FileDescription": description, "FileVersion": __version__,
               "InternalName": description, "OriginalFilename": filename, "ProductName": "TharOS",
               "ProductVersion": __version__,
               "Comments": f"TharOS launcher (Python {sys.version.split()[0]} runtime)"}
    table = _node("040904B0", children=[_node(k, (v + "\0").encode("utf-16-le"), text=True)
                                        for k, v in strings.items()])
    sfi = _node("StringFileInfo", children=[table])
    vfi = _node("VarFileInfo", children=[_node("Translation", struct.pack("<HH", LANG, 1200))])
    return _node("VS_VERSION_INFO", fixed, [sfi, vfi])


# --------------------------------------------------------------------------- icon, signature

def read_ico(path: Path) -> list[tuple[bytes, bytes]]:
    """[(14-byte group entry without id, image data)] from a .ico file."""
    data = path.read_bytes()
    _, _, count = struct.unpack_from("<HHH", data, 0)
    out = []
    for i in range(count):
        wd, ht, colors, res, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        out.append((struct.pack("<BBBBHHI", wd, ht, colors, res, planes, bits, size), data[offset:offset + size]))
    return out


def strip_signature(path: Path) -> None:
    """Drop the Authenticode certificate table: the copy is no longer Python's signed file."""
    data = bytearray(path.read_bytes())
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    dirs = opt + (112 if magic == 0x20B else 96)
    sec = dirs + 8 * 4                         # IMAGE_DIRECTORY_ENTRY_SECURITY
    off, size = struct.unpack_from("<II", data, sec)
    if off and size and off + size <= len(data):
        del data[off:off + size]
        struct.pack_into("<II", data, sec, 0, 0)
        path.write_bytes(bytes(data))


def _update(h, rtype: int, rid: int, payload: bytes | None) -> None:
    buf = ctypes.create_string_buffer(payload) if payload else None
    if not k32.UpdateResourceW(h, rtype, rid, LANG, buf, len(payload) if payload else 0):
        raise OSError(f"UpdateResourceW({rtype}, {rid}) failed: {ctypes.get_last_error()}")


def build_one(name: str, description: str) -> Path:
    src = PY_DIR / "pythonw.exe"
    dst = PY_DIR / name
    tmp = dst.with_suffix(".tmp.exe")
    shutil.copy2(src, tmp)
    strip_signature(tmp)
    h = k32.BeginUpdateResourceW(str(tmp), False)
    if not h:
        raise OSError(f"BeginUpdateResourceW failed: {ctypes.get_last_error()}")
    try:
        for rid in range(1, 13):               # Python's icons and its icon group
            k32.UpdateResourceW(h, RT_ICON, rid, LANG, None, 0)
        k32.UpdateResourceW(h, RT_GROUP_ICON, 1, LANG, None, 0)
        images = read_ico(ICON)
        group = struct.pack("<HHH", 0, 1, len(images))
        for i, (entry, img) in enumerate(images, 1):
            _update(h, RT_ICON, i, img)
            group += entry + struct.pack("<H", i)
        _update(h, RT_GROUP_ICON, 1, group)
        _update(h, RT_VERSION, 1, version_resource(description, name))
    except Exception:
        k32.EndUpdateResourceW(h, True)
        tmp.unlink(missing_ok=True)
        raise
    if not k32.EndUpdateResourceW(h, False):
        raise OSError(f"EndUpdateResourceW failed: {ctypes.get_last_error()}")
    try:
        tmp.replace(dst)
    except PermissionError:                    # the old launcher is running: swap it out by name
        old = dst.with_suffix(".old.exe")
        old.unlink(missing_ok=True)
        dst.rename(old)
        tmp.replace(dst)
    return dst


def main() -> int:
    if "--remove" in sys.argv:
        for name in LAUNCHERS:
            for p in (PY_DIR / name, (PY_DIR / name).with_suffix(".old.exe")):
                try:
                    p.unlink(missing_ok=True)
                except OSError as e:
                    print(f"! couldn't remove {p}: {e}")
        print("TharOS launchers removed")
        return 0
    if not (PY_DIR / "pythonw.exe").exists():
        print(f"! no pythonw.exe in {PY_DIR}")
        return 1
    try:
        for name, desc in LAUNCHERS.items():
            print(f"  Launcher    {build_one(name, desc)}")
    except OSError as e:
        print(f"! couldn't write the TharOS launchers into {PY_DIR} ({e}). "
              "TharOS still works; Task Manager will just show it as Python.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

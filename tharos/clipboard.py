"""The Windows clipboard: text, images and files, both ways (Win32 via ctypes; Pillow for images).

read()  -> {"kind": "text"|"image"|"files"|"empty", ...}; images are saved as PNG.
set_text / set_image / set_files put something on it (files as Explorer's CF_HDROP, so you can
paste them into a folder, a chat or an email).
sequence() changes whenever anything is copied (for /clipsync). is_private() is true for copies
that password managers mark as not-to-be-shared (Windows' clipboard-history exclusion formats).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import io
import time
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")

CF_UNICODETEXT, CF_DIB, CF_HDROP, CF_DIBV5 = 13, 8, 15, 17
GMEM_MOVEABLE = 0x0002
HWND_MESSAGE = W.HWND(-3)

user32.OpenClipboard.argtypes = [W.HWND]
user32.CloseClipboard.restype = W.BOOL
user32.EmptyClipboard.restype = W.BOOL
user32.GetClipboardData.argtypes = [W.UINT]
user32.GetClipboardData.restype = W.HANDLE
user32.SetClipboardData.argtypes = [W.UINT, W.HANDLE]
user32.SetClipboardData.restype = W.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [W.UINT]
user32.RegisterClipboardFormatW.argtypes = [W.LPCWSTR]
user32.RegisterClipboardFormatW.restype = W.UINT
user32.GetClipboardSequenceNumber.restype = W.DWORD
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.CreateWindowExW.restype = W.HWND
user32.DestroyWindow.argtypes = [W.HWND]
kernel32.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = W.HGLOBAL
kernel32.GlobalLock.argtypes = [W.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [W.HGLOBAL]
kernel32.GlobalSize.argtypes = [W.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalFree.argtypes = [W.HGLOBAL]
shell32.DragQueryFileW.argtypes = [W.HANDLE, W.UINT, W.LPWSTR, W.UINT]
shell32.DragQueryFileW.restype = W.UINT


class ClipboardError(Exception):
    pass


class _Open:
    """Open the clipboard with a private message-only window as owner (with no owner window,
    SetClipboardData can fail). Retries for a moment: another app may hold it."""

    def __enter__(self):
        self.hwnd = user32.CreateWindowExW(0, "STATIC", "TharOS clipboard", 0, 0, 0, 0, 0,
                                           HWND_MESSAGE, None, None, None)
        for _ in range(40):
            if user32.OpenClipboard(self.hwnd):
                return self
            time.sleep(0.025)
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
        raise ClipboardError("the clipboard is busy (another app has it open)")

    def __exit__(self, *exc):
        user32.CloseClipboard()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)


def sequence() -> int:
    return int(user32.GetClipboardSequenceNumber())


def _fmt(name: str) -> int:
    return user32.RegisterClipboardFormatW(name)


def _get_bytes(fmt: int) -> bytes | None:
    h = user32.GetClipboardData(fmt)
    if not h:
        return None
    p = kernel32.GlobalLock(h)
    if not p:
        return None
    try:
        return ctypes.string_at(p, kernel32.GlobalSize(h))
    finally:
        kernel32.GlobalUnlock(h)


def _put_bytes(fmt: int, data: bytes) -> None:
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        raise ClipboardError("out of memory")
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    if not user32.SetClipboardData(fmt, h):
        kernel32.GlobalFree(h)
        raise ClipboardError(f"SetClipboardData failed ({ctypes.get_last_error()})")


def is_private() -> bool:
    """Copied by a password manager (or anything else) that asked Windows not to keep or share it."""
    if user32.IsClipboardFormatAvailable(_fmt("ExcludeClipboardContentFromMonitorProcessing")):
        return True
    for name in ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
        f = _fmt(name)
        if user32.IsClipboardFormatAvailable(f):
            try:
                with _Open():
                    data = _get_bytes(f)
                if data and len(data) >= 4 and int.from_bytes(data[:4], "little") == 0:
                    return True
            except ClipboardError:
                pass
    return False


def read(image_dir: Path | None = None) -> dict:
    """What's on the clipboard. Files win over images, images over text (a copied file in Explorer
    also carries its name as text; a copied picture in a browser also carries HTML)."""
    if user32.IsClipboardFormatAvailable(CF_HDROP):
        with _Open():
            h = user32.GetClipboardData(CF_HDROP)
            files = []
            if h:
                n = shell32.DragQueryFileW(h, 0xFFFFFFFF, None, 0)
                for i in range(n):
                    size = shell32.DragQueryFileW(h, i, None, 0) + 1
                    buf = ctypes.create_unicode_buffer(size)
                    shell32.DragQueryFileW(h, i, buf, size)
                    files.append(buf.value)
        if files:
            return {"kind": "files", "files": files}
    png_fmt = _fmt("PNG")
    if any(user32.IsClipboardFormatAvailable(f) for f in (CF_DIB, CF_DIBV5, png_fmt)):
        img = _read_image(png_fmt)
        if img is not None:
            folder = image_dir or (Path(__file__).resolve().parent.parent / "state")
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"clipboard_{time.strftime('%Y%m%d_%H%M%S')}.png"
            img.save(path, "PNG")
            return {"kind": "image", "path": str(path), "size": list(img.size)}
    if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        with _Open():
            data = _get_bytes(CF_UNICODETEXT)
        if data is not None:
            text = data.decode("utf-16-le", "replace").split("\x00", 1)[0]
            if text:
                return {"kind": "text", "text": text}
    return {"kind": "empty"}


def _read_image(png_fmt: int):
    """A PIL image from the clipboard: the PNG format first (keeps transparency), then the DIB."""
    from PIL import Image
    with _Open():
        png = _get_bytes(png_fmt) if user32.IsClipboardFormatAvailable(png_fmt) else None
        dib = None if png else (_get_bytes(CF_DIB) if user32.IsClipboardFormatAvailable(CF_DIB) else None)
    try:
        if png:
            return Image.open(io.BytesIO(png)).copy()
        if dib:
            # A DIB is a BMP without its 14-byte file header: rebuild the header and let Pillow read it.
            header_size = int.from_bytes(dib[0:4], "little")
            bit_count = int.from_bytes(dib[14:16], "little")
            compression = int.from_bytes(dib[16:20], "little")
            colors = int.from_bytes(dib[32:36], "little")
            masks = 12 if compression == 3 and header_size == 40 else 0
            palette = (colors or (1 << bit_count if bit_count <= 8 else 0)) * 4
            offset = 14 + header_size + masks + palette
            bmp = b"BM" + (14 + len(dib)).to_bytes(4, "little") + b"\0\0\0\0" + offset.to_bytes(4, "little") + dib
            return Image.open(io.BytesIO(bmp)).copy()
    except Exception:
        pass
    from PIL import ImageGrab                                           # Pillow's own reader as a last try
    got = ImageGrab.grabclipboard()
    return got if hasattr(got, "save") else None


def set_text(text: str) -> int:
    data = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\x00").encode("utf-16-le")
    with _Open():
        user32.EmptyClipboard()
        _put_bytes(CF_UNICODETEXT, data)
    return sequence()


def set_image(path: str | Path) -> int:
    """Put a picture on the clipboard as both PNG (modern apps, transparency) and DIB (everything else)."""
    from PIL import Image
    with Image.open(path) as im:
        im.load()
        rgba = im.convert("RGBA")
    png = io.BytesIO()
    rgba.save(png, "PNG")
    bmp = io.BytesIO()
    rgba.convert("RGB").save(bmp, "BMP")
    dib = bmp.getvalue()[14:]
    with _Open():
        user32.EmptyClipboard()
        _put_bytes(CF_DIB, dib)
        _put_bytes(_fmt("PNG"), png.getvalue())
    return sequence()


def set_files(paths: list[str | Path]) -> int:
    """Put files on the clipboard like Explorer's Copy, so Ctrl+V pastes the files themselves."""
    full = [str(Path(p).resolve()) for p in paths]
    for p in full:
        if not Path(p).exists():
            raise FileNotFoundError(p)
    # DROPFILES {DWORD pFiles; POINT pt; BOOL fNC; BOOL fWide} then a double-NUL-terminated wide list.
    header = (20).to_bytes(4, "little") + b"\0" * 8 + b"\0" * 4 + (1).to_bytes(4, "little")
    body = ("\x00".join(full) + "\x00\x00").encode("utf-16-le")
    with _Open():
        user32.EmptyClipboard()
        _put_bytes(CF_HDROP, header + body)
        _put_bytes(_fmt("Preferred DropEffect"), (1).to_bytes(4, "little"))   # DROPEFFECT_COPY
    return sequence()


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}


def set_any(paths: list[str]) -> tuple[str, int]:
    """One picture goes on as an image (paste it into a chat or a document); anything else as files."""
    if len(paths) == 1 and Path(paths[0]).suffix.lower() in IMAGE_EXT:
        return "image", set_image(paths[0])
    return "files", set_files(paths)

"""Draw the TharOS logo and write the .ico files in assets/ (build-time only; needs Pillow).

The mark: a dark rounded tile with a bold amber "T" and a terminal cursor block, "T_",
a terminal prompt you reach from your phone. Each icon size is drawn on its own grid (not
scaled down from 256 px), so the 16 px tray icon stays crisp.
  tharos.ico    the app icon (Start menu, Apps & Features, windows)
  tray_on.ico   tray, TharOS running (amber)
  tray_off.ico  tray, TharOS stopped (grey)
  tharos.png    256 px preview
  botpic.png    640 px square Telegram bot profile picture: opaque, full-bleed, the mark kept
                inside the circle Telegram crops to (set it with @BotFather -> /setuserpic)
Run:  python scripts/make_icons.py
"""
from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ASSETS = Path(__file__).resolve().parent.parent / "assets"
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
SS = 8  # supersampling

TILE_TOP, TILE_BOTTOM = (31, 41, 55), (10, 15, 26)
AMBER_TOP, AMBER_BOTTOM = (252, 211, 77), (245, 158, 11)
GREY_TOP, GREY_BOTTOM = (156, 163, 175), (107, 114, 128)


def _gradient(size: int, top, bottom) -> Image.Image:
    g = Image.new("RGBA", (1, size))
    for y in range(size):
        t = y / max(1, size - 1)
        g.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    return g.resize((size, size))


def _glyph(S: int, u: float, snap, small: bool, scale: float = 1.0) -> Image.Image:
    """The "T_" mask on an S x S canvas (16-unit design grid), optionally scaled about the centre."""
    def g(v):
        return snap(u * (8 + (v - 8) * scale))
    glyph = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(glyph)
    r = 0 if small else u * 0.45 * scale
    # The T: crossbar and stem, slightly left of centre to leave room for the cursor.
    d.rounded_rectangle([g(2.6), g(3.2), g(11.4) - 1, g(5.8) - 1], radius=r, fill=255)
    d.rounded_rectangle([g(5.6), g(3.2), g(8.4) - 1, g(12.8) - 1], radius=r, fill=255)
    # The cursor: a block to the right of the stem's foot.
    d.rounded_rectangle([g(9.6), g(10.6), g(13.2) - 1, g(12.8) - 1], radius=r, fill=255)
    return glyph


def draw(size: int, on: bool = True) -> Image.Image:
    S = size * SS
    u = S / 16.0                                       # design grid: 16 x 16 units

    def snap(v):                                       # align edges to real pixels at small sizes
        return round(v / SS) * SS if size <= 32 else v

    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    inset = 0 if size <= 24 else u * 0.5
    ImageDraw.Draw(mask).rounded_rectangle([inset, inset, S - inset - 1, S - inset - 1],
                                           radius=u * (3.2 if size > 24 else 3.6), fill=255)
    img.paste(_gradient(S, TILE_TOP, TILE_BOTTOM), (0, 0), mask)

    glyph = _glyph(S, u, snap, small=size <= 24)
    top, bottom = (AMBER_TOP, AMBER_BOTTOM) if on else (GREY_TOP, GREY_BOTTOM)
    img.paste(_gradient(S, top, bottom), (0, 0), glyph)
    return img.resize((size, size), Image.LANCZOS)


def draw_botpic(size: int = 640) -> Image.Image:
    """Square, opaque, full-bleed: Telegram shows it as a circle, so the mark sits well inside."""
    S = size * 2
    u = S / 16.0
    img = _gradient(S, (30, 38, 54), (8, 12, 22)).convert("RGB")
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse([S * 0.22, S * 0.2, S * 0.78, S * 0.8], fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.12))
    img.paste(Image.new("RGB", (S, S), AMBER_BOTTOM), (0, 0), glow)       # soft amber halo
    glyph = _glyph(S, u, lambda v: v, small=False, scale=0.68)
    shadow = glyph.filter(ImageFilter.GaussianBlur(S * 0.012))
    img.paste(Image.new("RGB", (S, S), (0, 0, 0)), (0, round(S * 0.008)), shadow.point(lambda a: a * 0.45))
    img.paste(_gradient(S, AMBER_TOP, AMBER_BOTTOM).convert("RGB"), (0, 0), glyph)
    return img.resize((size, size), Image.LANCZOS)


def write_ico(path: Path, images: list[Image.Image]) -> None:
    """ICO with one PNG per size (supported since Windows Vista)."""
    blobs = []
    for im in images:
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        blobs.append(buf.getvalue())
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for im, blob in zip(images, blobs):
        w = im.width if im.width < 256 else 0
        entries += struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(head + entries + b"".join(blobs))


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    write_ico(ASSETS / "tharos.ico", [draw(s) for s in SIZES])
    write_ico(ASSETS / "tray_on.ico", [draw(s) for s in SIZES[:7]])
    write_ico(ASSETS / "tray_off.ico", [draw(s, on=False) for s in SIZES[:7]])
    draw(256).save(ASSETS / "tharos.png")
    bot = draw_botpic(640)
    bot.save(ASSETS / "botpic.png")
    # Preview as Telegram shows it: cropped to a circle.
    m = Image.new("L", bot.size, 0)
    ImageDraw.Draw(m).ellipse([0, 0, bot.width - 1, bot.height - 1], fill=255)
    prev = Image.new("RGB", bot.size, (255, 255, 255))
    prev.paste(bot, (0, 0), m)
    prev.resize((320, 320), Image.LANCZOS).save(ASSETS.parent / "state" / "botpic_preview.png")
    # Contact sheet for a quick look: every size, on and off, on a light and a dark strip.
    sheet = Image.new("RGBA", (sum(SIZES) + 12 * len(SIZES) + 12, 2 * (256 + 24) * 2), (0, 0, 0, 0))
    y = 0
    for bg in ((243, 244, 246, 255), (32, 32, 32, 255)):
        for on in (True, False):
            strip = Image.new("RGBA", (sheet.width, 280), bg)
            x = 12
            for s in SIZES:
                strip.alpha_composite(draw(s, on), (x, 12 + 256 - s))
                x += s + 12
            sheet.alpha_composite(strip, (0, y))
            y += 280
    sheet.save(ASSETS.parent / "state" / "icon_sheet.png")
    print("icons written to", ASSETS)


if __name__ == "__main__":
    main()

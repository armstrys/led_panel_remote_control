"""Countdown-to-midnight clock for the LED wall (64x64).

     DAYS       label, the biggest size that fits
       5        the number, huge
    03:35       hours:minutes left, Pacific time
   =====>       bar: progress through the current hour

Legibility rules learned the hard way on this wall:
  * nothing below ~18 px - the first draft's 8 px captions quantized into mush
    ("NEW YEAR" came off the glass as "NIKAIR"), so no caption rows at all;
  * three lines, one idea each, sized to fill the height rather than sit in
    hard-coded bands.

Seconds are absent on purpose: the board polls every 2 s, so a seconds digit
would visibly trail by 0-3 s. A minute is the finest grain this display tells
honestly.

Drawn for the viewer; the server gamma-corrects, dithers and quantizes.
"""

from __future__ import annotations

import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

W, H = 64, 64
BAR_H = 4
TZ = ZoneInfo("America/Los_Angeles")
TARGET = datetime(2027, 1, 1, 0, 0, 0, tzinfo=TZ)

WHITE = (255, 255, 255)
DIM = (200, 200, 200)
ACCENT = (255, 196, 0)  # gold; reads cleanly after gamma 2.6 quantization


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def text(img: Image.Image, x: int, y: int, s: str, size: int = 10, fill=WHITE, align="c") -> int:
    """Hard-edged text: a 1-bit threshold survives the dither without speckle."""
    f = font(size)
    bb = f.getbbox(s)
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    tmp = Image.new("RGB", (w + 2, h + 2), (0, 0, 0))
    ImageDraw.Draw(tmp).text((1 - bb[0], 1 - bb[1]), s, font=f, fill=(255, 255, 255))
    mask = tmp.point(lambda v: 255 if v > 96 else 0).convert("L")
    if align == "c":
        x = x - w // 2
    elif align == "r":
        x = x - w
    img.paste(Image.new("RGB", (w + 2, h + 2), fill), (x - 1, y - 1), mask)
    return w


def width(s: str, size: int) -> int:
    bb = font(size).getbbox(s)
    return bb[2] - bb[0]


def height(s: str, size: int) -> int:
    bb = font(size).getbbox(s)
    return bb[3] - bb[1]


def fit(s: str, max_size: int, max_width: int = 62, min_size: int = 10) -> int:
    """Largest size <= max_size whose drawn width fits the wall."""
    size = max_size
    while size > min_size and width(s, size) > max_width:
        size -= 1
    return size


def remaining(now: datetime) -> tuple[int, int, int]:
    """(days, hours, minutes); clamps at zero after midnight."""
    total = max(0, int((TARGET - now).total_seconds()))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    return days, hours, rest // 60


def stack(img: Image.Image, lines: list[tuple[str, int, tuple]], gap: int = 2) -> None:
    """Centre a list of (text, max_size, color) lines vertically."""
    sized = []
    for s, max_size, color in lines:
        size = fit(s, max_size)
        sized.append((s, size, color, height(s, size)))
    total = sum(h for *_, h in sized) + gap * (len(sized) - 1)
    y = max(0, (H - BAR_H - 1 - total) // 2)
    for s, size, color, h in sized:
        text(img, W // 2, y, s, size=size, fill=color)
        y += h + gap


def render(now: datetime | None = None) -> Image.Image:
    now = now or datetime.now(TZ)
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)

    if now >= TARGET:
        stack(img, [("HAPPY", 18, ACCENT), ("NEW", 26, WHITE), ("YEAR", 26, WHITE)])
        return img

    days, hours, minutes = remaining(now)

    if days > 0:
        lines = [
            ("NEW YEAR", 12, DIM),
            (str(days), 30, ACCENT),
            ("DAY" if days == 1 else "DAYS", 16, DIM),
            (f"{hours:02d}:{minutes:02d}", 16, WHITE),
        ]
    elif hours > 0:
        lines = [
            ("NEW YEAR", 12, DIM),
            (str(hours), 30, ACCENT),
            ("HOUR" if hours == 1 else "HOURS", 16, DIM),
            (f"{minutes:02d} MIN", 14, WHITE),
        ]
    else:
        lines = [
            ("NEW YEAR", 12, DIM),
            (str(minutes), 30, ACCENT),
            ("MINUTE" if minutes == 1 else "MINUTES", 14, DIM),
        ]
    stack(img, lines)

    # progress through the current hour at minute grain: the frame is then
    # byte-stable for a whole minute, so publish only fires on a real change
    y = H - BAR_H
    d.rectangle([0, y, W - 1, H - 1], fill=(160, 160, 160))
    d.rectangle([0, y, max(1, round((W - 1) * minutes / 60)), H - 1], fill=ACCENT)
    return img


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/countdown.png"
    now = datetime.now(TZ)
    render(now).save(out)
    days, hours, minutes = remaining(now)
    print(f"{now:%Y-%m-%d %H:%M %Z} -> {days}d {hours:02d}:{minutes:02d} (target {TARGET:%Y-%m-%d %H:%M %Z})")
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

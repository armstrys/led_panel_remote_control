"""Countdown clock for the LED wall (64x64).

Caller supplies the target and label — there is no built-in date or event:

     label      the event name, the biggest size that fits
       5        the number, huge
    03:35       hours:minutes left, in the target's timezone
   =====>       bar: progress through the current hour

Legibility rules learned the hard way on this wall:
  * nothing below ~18 px - the first draft's 8 px captions quantized into mush
    (a short label came off the glass as "NIKAIR"), so no caption rows at all;
  * three lines, one idea each, sized to fill the height rather than sit in
    hard-coded bands.

Seconds are absent on purpose: the board polls every 2 s, so a seconds digit
would visibly trail by 0-3 s. A minute is the finest grain this display tells
honestly.

Drawn for the viewer; the server gamma-corrects, dithers and quantizes.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

W, H = 64, 64
BAR_H = 4

WHITE = (255, 255, 255)
DIM = (200, 200, 200)
ACCENT = (255, 196, 0)  # gold; reads cleanly after gamma 2.6 quantization


def parse_target(value: str, tz_name: str | None = None) -> datetime:
    """Parse an ISO8601 target; it needs an offset or an explicit --tz."""
    dt = datetime.fromisoformat(value)
    if tz_name:
        tz = ZoneInfo(tz_name)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        else:
            dt = dt.astimezone(tz)
    elif dt.tzinfo is None:
        raise ValueError("target needs a UTC offset or --tz")
    return dt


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


def remaining(now: datetime, target: datetime) -> tuple[int, int, int]:
    """(days, hours, minutes); clamps at zero after the target."""
    total = max(0, int(target.timestamp() - now.timestamp()))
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


def render(
    now: datetime | None = None,
    target: datetime | None = None,
    label: str = "",
) -> Image.Image:
    if target is None:
        raise ValueError("target is required")
    now = now or datetime.now(target.tzinfo)
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    header = [(label, 12, DIM)] if label else []

    if target.timestamp() - now.timestamp() <= 0:
        stack(img, header + [("0", 30, ACCENT), ("MINUTES", 14, DIM)])
        return img

    days, hours, minutes = remaining(now, target)

    if days > 0:
        lines = header + [
            (str(days), 30, ACCENT),
            ("DAY" if days == 1 else "DAYS", 16, DIM),
            (f"{hours:02d}:{minutes:02d}", 16, WHITE),
        ]
    elif hours > 0:
        lines = header + [
            (str(hours), 30, ACCENT),
            ("HOUR" if hours == 1 else "HOURS", 16, DIM),
            (f"{minutes:02d} MIN", 14, WHITE),
        ]
    else:
        lines = header + [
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
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="/tmp/countdown.png")
    ap.add_argument("--target", required=True, help="ISO8601 target with UTC offset")
    ap.add_argument("--label", default="", help="event label above the number")
    ap.add_argument("--tz", default=None, help="IANA timezone for a naive --target")
    a = ap.parse_args()
    try:
        target = parse_target(a.target, a.tz)
    except ValueError as exc:
        ap.error(str(exc))
    now = datetime.now(target.tzinfo)
    render(now, target, a.label).save(a.out)
    days, hours, minutes = remaining(now, target)
    print(f"{now:%Y-%m-%d %H:%M %Z} -> {days}d {hours:02d}:{minutes:02d} (target {target:%Y-%m-%d %H:%M %Z})")
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

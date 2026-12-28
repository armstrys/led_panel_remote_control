"""Countdown clock for the 4-panel vertical wall (64x128).

Caller supplies the target and label — there is no built-in date or event.
Bigger format, more colour: a gradient-filled hero number, a hue-ramped header
strip, a coloured unit word, and a progress bar that runs green -> amber -> red.
The background carries a faint blue wash at the top so the top panel is not a
dead black rectangle.

Colours are authored as RGB332 *levels* (r 0-7, g 0-7, b 0-3) rather than as
RGB bytes: the server gamma-corrects with 2.6 before quantizing, so a byte value
of 128 lands near black. `lvl()` inverts that curve, which is also why
interpolating in level space gives a truthful gradient — levels are linear
light.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

import numpy as np
from countdown import parse_target
from PIL import Image, ImageDraw, ImageFont

W, H = 64, 128
GAMMA = 2.6


def lvl(r: float, g: float, b: float) -> tuple[int, int, int]:
    """RGB332 level (0-7, 0-7, 0-3) -> the RGB byte value that quantizes to it."""
    return (
        round(255 * (max(0.0, min(7.0, r)) / 7) ** (1 / GAMMA)),
        round(255 * (max(0.0, min(7.0, g)) / 7) ** (1 / GAMMA)),
        round(255 * (max(0.0, min(3.0, b)) / 3) ** (1 / GAMMA)),
    )


def ramp(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> list[tuple[int, int, int]]:
    """Interpolate between two level colours, in level space."""
    out = []
    for i in range(64):
        t = i / 63
        out.append(
            lvl(
                a[0] + (b[0] - a[0]) * t,
                a[1] + (b[1] - a[1]) * t,
                a[2] + (b[2] - a[2]) * t,
            )
        )
    return out


# hues, as RGB332 levels
WHITE = lvl(7, 7, 3)
SOFT = lvl(5, 6, 3)
GOLD_TOP, GOLD_BOT = (7, 6, 1), (7, 3, 0)  # amber -> red-orange
CYAN, MINT = lvl(0, 6, 3), lvl(2, 7, 2)
MAGENTA, BLUE = (7, 1, 3), (1, 2, 3)
STRIP = ramp(MAGENTA, (7, 4, 0))
BAR = ramp((1, 6, 2), (7, 6, 0)) + ramp((7, 6, 0), (7, 2, 0))


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def text(
    img: Image.Image, x: int, y: int, s: str, size: int = 10, fill=WHITE, align="c"
) -> int:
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


def gtext(
    img: Image.Image,
    x: int,
    y: int,
    s: str,
    size: int,
    top: tuple[float, float, float],
    bot: tuple[float, float, float],
    align: str = "c",
) -> int:
    """Text filled with a vertical linear-light gradient."""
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
    cols = np.zeros((h + 2, w + 2, 3), dtype=np.uint8)
    for row in range(h + 2):
        t = row / max(1, h + 1)
        cols[row, :, :] = lvl(
            top[0] + (bot[0] - top[0]) * t,
            top[1] + (bot[1] - top[1]) * t,
            top[2] + (bot[2] - top[2]) * t,
        )
    img.paste(Image.fromarray(cols), (x - 1, y - 1), mask)
    return w


def width(s: str, size: int) -> int:
    bb = font(size).getbbox(s)
    return bb[2] - bb[0]


def height(s: str, size: int) -> int:
    bb = font(size).getbbox(s)
    return bb[3] - bb[1]


def fit(s: str, max_size: int, max_width: int = 62, min_size: int = 10) -> int:
    size = max_size
    while size > min_size and width(s, size) > max_width:
        size -= 1
    return size


def remaining(now: datetime, target: datetime) -> tuple[int, int, int]:
    total = max(0, int(target.timestamp() - now.timestamp()))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    return days, hours, rest // 60


def sprite(img: Image.Image, strip: list[tuple[int, int, int]]) -> None:
    """Horizontal gradient strip across the top: the card's colour signature."""
    cols = np.zeros((3, W, 3), dtype=np.uint8)
    for x in range(W):
        cols[:, x, :] = strip[int(x / (W - 1) * 63)]
    img.paste(Image.fromarray(cols), (0, 0))


def burst(
    img: Image.Image, cx: int, cy: int, radius: int, hue: tuple[float, float, float]
) -> None:
    """A firework: rays of dots fading out, plus a bright core."""
    d = ImageDraw.Draw(img)
    for k in range(12):
        ang = k * np.pi / 6
        # the ray's colour fades toward the tip, so a burst reads as many hues
        for step in range(2, radius + 1, 3):
            t = step / radius
            c = lvl(
                hue[0] * (1 - t) + 6.5 * t,
                hue[1] * (1 - t) + 5.5 * t,
                hue[2] * (1 - t) + 1.0 * t,
            )
            x = round(cx + np.cos(ang) * step)
            y = round(cy + np.sin(ang) * step * 0.62)
            if 0 <= x < W - 1 and 0 <= y < H - 1:
                d.rectangle([x, y, x + 1, y + 1], fill=c)
    d.rectangle([cx - 1, cy - 1, cx + 2, cy + 2], fill=WHITE)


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

    # faint blue wash at the top so the header panel is not dead black
    for y in range(40):
        t = y / 39
        d.line([(0, y), (W - 1, y)], fill=lvl(0, 0, 1.0 * (1 - t) * 0.9))
    sprite(img, STRIP)

    if target.timestamp() - now.timestamp() <= 0:
        if label:
            text(img, W // 2, 10, label, size=fit(label, 18), fill=lvl(7, 5, 0))
        text(img, W // 2, 32, "0", size=fit("0", 52), fill=WHITE)
        text(img, W // 2, 74, "MINUTES", size=fit("MINUTES", 22), fill=WHITE)
        burst(img, 32, 112, 22, MAGENTA)
        return img

    days, hours, minutes = remaining(now, target)
    if label:
        text(img, W // 2, 10, label, size=fit(label, 13), fill=SOFT)
    text(img, W // 2, 27, str(target.year), size=11, fill=CYAN)

    if days > 0:
        hero, unit, sub = (
            str(days),
            "DAY" if days == 1 else "DAYS",
            f"{hours:02d}:{minutes:02d}",
        )
    elif hours > 0:
        hero, unit, sub = (
            str(hours),
            "HOUR" if hours == 1 else "HOURS",
            f"{minutes:02d} MIN",
        )
    else:
        hero, unit, sub = str(minutes), "MINUTE" if minutes == 1 else "MINUTES", ""

    hero_size = fit(hero, 52)
    unit_size = fit(unit, 22)
    sub_size = fit(sub, 22) if sub else 0
    # stack from a fixed top, in measured heights, so nothing runs under the bar
    y = 44
    gtext(img, W // 2, y, hero, hero_size, GOLD_TOP, GOLD_BOT)
    y += height(hero, hero_size) + 4
    text(img, W // 2, y, unit, size=unit_size, fill=MINT)
    y += height(unit, unit_size) + 3
    if sub:
        text(img, W // 2, y, sub, size=sub_size, fill=WHITE)

    # progress through the current hour, in colour: green -> amber -> red
    filled = max(1, round((W - 1) * minutes / 60))
    bar = Image.new("RGB", (W, 5), lvl(1, 1, 1))
    bar.paste(
        Image.fromarray(np.array([[BAR[x] for x in range(filled)]], dtype=np.uint8)),
        (0, 0),
    )
    img.paste(bar, (0, H - 8))
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="/tmp/countdown-tall.png")
    ap.add_argument("--target", required=True, help="ISO8601 target with UTC offset")
    ap.add_argument("--label", default="", help="event label above the year")
    ap.add_argument("--tz", default=None, help="IANA timezone for a naive --target")
    a = ap.parse_args()
    try:
        target = parse_target(a.target, a.tz)
    except ValueError as exc:
        ap.error(str(exc))
    now = datetime.now(target.tzinfo)
    render(now, target, a.label).save(a.out)
    days, hours, minutes = remaining(now, target)
    print(f"{now:%Y-%m-%d %H:%M %Z} -> {days}d {hours:02d}:{minutes:02d}")
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

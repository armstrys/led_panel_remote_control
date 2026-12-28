"""The four-across portrait wall: 128x64, one canvas.

Four 64x32 panels sit on their side in a row, so the wall is 128 wide and 64
tall and there are physical seams at x = 32, 64 and 96. The seams are *hardware*,
not a layout grid: the design is composed for the whole 128x64 surface, and a
seam is only something to keep an eye on (a letterform sliced by 1-2 px of dead
glass reads as a fault). Nothing here is built out of four separate pictures.

Colours are authored as RGB332 levels through `lvl()` (from countdown_tall): the
server gamma-corrects with 2.6 before quantizing, so byte values land dark.

Three screens:
  render_countdown()  label / target year, a hero number, the unit word, the clock
  render_reached()    the label with a firework band once the target passes
  render_gamecast()   away and home scores, clock, field strip, win probability
"""

from __future__ import annotations

import argparse
from datetime import datetime

import numpy as np
from countdown import parse_target
from countdown_tall import lvl
from nflgamecast import Game, Team, hexcolor, lift
from PIL import Image, ImageDraw, ImageFont

W, H = 128, 64

WHITE = lvl(7, 7, 3)
SOFT = lvl(5, 6, 3)
PALE = lvl(4, 5, 3)
GOLD = lvl(7, 6, 1)
CYAN = lvl(0, 6, 3)
MINT = lvl(2, 7, 2)
TURF = lvl(0, 4, 0)  # b=0: any blue at all turns the grass teal
TURF_LINE = lvl(1, 4, 0)
TURF_MARK = lvl(7, 7, 1)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def width(s: str, size: int) -> int:
    bb = font(size).getbbox(s)
    return bb[2] - bb[0]


def height(s: str, size: int) -> int:
    bb = font(size).getbbox(s)
    return bb[3] - bb[1]


def fit(s: str, max_size: int, max_width: int = W - 8, min_size: int = 9) -> int:
    size = max_size
    while size > min_size and width(s, size) > max_width:
        size -= 1
    return size


# Every text run records its bounding box so a layout can be *checked* for
# collisions instead of eyeballed. Two elements may not share a pixel; a
# composer that fits by construction does not need this, one that stacks text
# at measured y offsets does.
_BOXES: list[tuple[str, int, int, int, int]] = []


def trace_reset() -> None:
    _BOXES.clear()


def trace_record(label: str, x0: int, y0: int, x1: int, y1: int) -> None:
    _BOXES.append((label, x0, y0, x1, y1))


def overlaps(boxes=None) -> list[tuple[str, str]]:
    """Text runs whose rectangles intersect, as (a, b) label pairs."""
    boxes = _BOXES if boxes is None else boxes
    hits = []
    for i, (la, ax0, ay0, ax1, ay1) in enumerate(boxes):
        for lb, bx0, by0, bx1, by1 in boxes[i + 1 :]:
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                hits.append((la, lb))
    return hits


def mask(s: str, size: int) -> tuple[Image.Image, int, int]:
    """Hard-edged 1-bit glyph mask: a threshold survives the dither cleanly."""
    f = font(size)
    bb = f.getbbox(s)
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    tmp = Image.new("RGB", (w + 2, h + 2), (0, 0, 0))
    ImageDraw.Draw(tmp).text((1 - bb[0], 1 - bb[1]), s, font=f, fill=(255, 255, 255))
    return tmp.point(lambda v: 255 if v > 96 else 0).convert("L"), w, h


def mix3(a, b, t: float = 0.65) -> tuple[int, int, int]:
    """Blend toward another byte colour (for a tinted label)."""
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def text(
    img: Image.Image, x: int, y: int, s: str, size: int = 12, fill=WHITE, align="l"
) -> int:
    m, w, h = mask(s, size)
    if align == "c":
        x -= w // 2
    elif align == "r":
        x -= w
    img.paste(Image.new("RGB", (w + 2, h + 2), fill), (x - 1, y - 1), m)
    trace_record(s, x - 1, y - 1, x + w, y + h)
    return w


def gtext(img: Image.Image, x: int, y: int, s: str, size: int, top, bot) -> int:
    """Text filled with a vertical gradient — the big number's colour."""
    m, w, h = mask(s, size)
    x -= w // 2
    cols = np.zeros((h + 2, w + 2, 3), dtype=np.uint8)
    for row in range(h + 2):
        t = row / max(1, h + 1)
        cols[row, :, :] = lvl(
            top[0] + (bot[0] - top[0]) * t,
            top[1] + (bot[1] - top[1]) * t,
            top[2] + (bot[2] - top[2]) * t,
        )
    img.paste(Image.fromarray(cols), (x - 1, y - 1), m)
    trace_record(s, x - 1, y - 1, x + w, y + h)
    return w


def remaining(now: datetime, target: datetime) -> tuple[int, int, int]:
    total = max(0, int(target.timestamp() - now.timestamp()))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    return days, hours, rest // 60


def burst(img: Image.Image, cx: int, cy: int, radius: int, hue) -> None:
    d = ImageDraw.Draw(img)
    for k in range(10):
        ang = k * np.pi / 5
        for step in range(2, radius + 1, 3):
            t = step / radius
            c = lvl(
                hue[0] * (1 - t) + 7 * t,
                hue[1] * (1 - t) + 6 * t,
                hue[2] * (1 - t) + 2 * t,
            )
            x = round(cx + np.cos(ang) * step)
            y = round(cy + np.sin(ang) * step * 0.8)
            if 0 <= x < W - 1 and 0 <= y < H - 1:
                d.rectangle([x, y, x + 1, y + 1], fill=c)
    d.rectangle([cx - 1, cy - 1, cx + 1, cy + 1], fill=WHITE)


def render_countdown(
    now: datetime | None = None,
    target: datetime | None = None,
    label: str = "",
) -> Image.Image:
    if target is None:
        raise ValueError("target is required")
    now = now or datetime.now(target.tzinfo)
    if target.timestamp() - now.timestamp() <= 0:
        return render_reached(label)
    trace_reset()

    days, hours, minutes = remaining(now, target)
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

    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)

    # header rule: the label on the left, the target year on the right
    if label:
        text(img, 2, 2, label, size=fit(label, 12, max_width=96, min_size=8), fill=SOFT)
    text(img, W - 2, 2, str(target.year), size=12, fill=CYAN, align="r")

    # everything else starts below the header: top = 14 leaves the 10 px header
    # band plus a 3 px gutter, and the bottom bar takes the last 6
    top = 14
    z = fit(hero, 40, max_width=60)
    gtext(
        img,
        34,
        top + max(0, (H - 8 - top - height(hero, z)) // 2),
        hero,
        z,
        (7, 6, 1),
        (7, 3, 0),
    )

    # right column: the unit word, then the time
    uz = fit(unit, 26, max_width=58)
    text(img, 68, top, unit, size=uz, fill=MINT)
    if sub:
        text(img, 68, top + height(unit, uz) + 5, sub, size=fit(sub, 20, max_width=58))

    # the passing hour as a colour bar along the bottom
    d.rectangle([2, H - 6, W - 3, H - 3], fill=lvl(1, 1, 1))
    filled = max(1, round((W - 5) * minutes / 60))
    d.rectangle(
        [2, H - 6, 1 + filled, H - 3], fill=lvl(2, 7, 1) if minutes < 45 else GOLD
    )
    return img


def render_reached(label: str = "") -> Image.Image:
    trace_reset()
    img = Image.new("RGB", (W, H), (0, 0, 0))
    if label:
        text(
            img,
            W // 2,
            19,
            label,
            size=fit(label, 26, max_width=W - 8),
            fill=WHITE,
            align="c",
        )
    burst(img, 20, 53, 12, (7, 1, 3))  # magenta
    burst(img, 52, 56, 13, (1, 2, 3))  # blue
    burst(img, 84, 52, 14, (7, 6, 0))  # gold
    burst(img, 112, 55, 10, (2, 7, 2))  # mint
    return img


def _field_strip(img: Image.Image, g: Game, y: int, h: int) -> None:
    """A horizontal field: away's end zone left, home's right, ball spotted."""
    d = ImageDraw.Draw(img)
    d.rectangle([0, y, W - 1, y + h], fill=TURF)
    d.rectangle([0, y, 11, y + h], fill=g.away.color)
    d.rectangle([W - 12, y, W - 1, y + h], fill=g.home.color)
    for i in range(1, 10):
        x = 12 + round((W - 25) * i / 10)
        d.line([(x, y + 1), (x, y + h - 1)], fill=TURF_LINE)
    if g.yardline is not None:
        bx = 12 + round((W - 25) * max(0, min(100, g.yardline)) / 100)
        d.rectangle([bx - 1, y, bx + 1, y + h - 1], fill=TURF_MARK)


def render_gamecast(g: Game | None = None) -> Image.Image:
    """Bands, top to bottom, each with room measured before anything is drawn.

    0..10   "CIN 37%"  .  "63% IND"        team + win probability
    11..34  score  .  clock  .  score      the hero numbers, clock between them
    36..45  "3RD & 7"                      down and distance
    47..57  field strip                    ball on, in turf green
    60..63  win probability bar
    """
    g = g or demo()
    trace_reset()
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)

    hp = None if g.win_home is None else round(g.win_home * 100)
    ap = None if hp is None else 100 - hp

    # band 0: team + win probability, one at each end. The home label is the
    # team's colour lifted toward white: a plain navy on black is the dimmest
    # thing on the panel and disappears at low brightness.
    away_label = f"{g.away.abbr} {ap}%" if ap is not None else g.away.abbr
    home_label = f"{hp}% {g.home.abbr}" if hp is not None else g.home.abbr
    text(
        img,
        2,
        2,
        away_label,
        size=fit(away_label, 12, 56),
        fill=mix3(g.away.color, WHITE, 0.35),
    )
    text(
        img,
        W - 2,
        2,
        home_label,
        size=fit(home_label, 12, 56),
        fill=mix3(g.home.color, WHITE, 0.35),
        align="r",
    )

    # band 1: the scores are the hero, the clock sits between them. The clock is
    # fitted to whatever the scores leave free — a 3-digit score closes the gap.
    left = str(g.away.score)
    right = str(g.home.score)
    sz = fit(max(left, right, key=len), 30, max_width=44)
    text(img, 2, 13, left, size=sz, fill=WHITE)
    text(img, W - 2, 13, right, size=sz, fill=WHITE, align="r")
    gap = W - 4 - 2 * width(max(left, right, key=len), sz)
    if g.state == "post":
        state_text = "FINAL"
    elif g.state == "pre":
        state_text = "KICKOFF"
    else:
        state_text = f"Q{g.period} {g.clock}"
    mid_y = 13 + (height(left, sz) - height(state_text, 11)) // 2
    text(
        img,
        W // 2,
        mid_y,
        state_text,
        size=fit(state_text, 11, max(8, gap - 4)),
        fill=GOLD,
        align="c",
    )

    # band 2: how far to go
    if g.down:
        mid = f"{['1ST', '2ND', '3RD', '4TH'][g.down - 1]} & {g.distance}"
        text(img, W // 2, 36, mid, size=fit(mid, 12, 72), fill=PALE, align="c")
    elif g.drive:
        text(
            img,
            W // 2,
            36,
            g.drive[:16],
            size=fit(g.drive[:16], 11, 72),
            fill=PALE,
            align="c",
        )

    # band 3: the field, then band 4: the win probability bar. Both are shapes,
    # so they get traced as zones: text may not fall into them.
    _field_strip(img, g, 47, 11)
    trace_record("[field]", 0, 47, W, 58)
    if hp is not None:
        # away first, matching the header order (CIN on the left, IND on the
        # right): the bar reads as the same left-to-right as the labels above
        split = max(2, min(W - 3, round((W - 1) * (1 - g.win_home))))
        d.rectangle([0, 60, split, H - 1], fill=g.away.color)
        d.rectangle([split + 1, 60, W - 1, H - 1], fill=g.home.color)
        trace_record("[prob bar]", 0, 60, W, H)
    return img


def demo() -> Game:
    return Game(
        away=Team("CIN", 27, lift(hexcolor("fb4f14")), "4"),
        home=Team("IND", 16, lift(hexcolor("002c5f")), "11"),
        period=3,
        clock="6:05",
        state="in",
        down=3,
        distance=7,
        possession="11",
        yardline=42,
        possession_text="3rd & 7 at CIN 42",
        drive="8 plays, 54 yards, 3:12",
        last_play="J. Herbert pass to K. Allen for 12 yards",
        win_home=0.63,
    )


def render(
    now: datetime | None = None,
    target: datetime | None = None,
    label: str = "",
) -> Image.Image:
    """What the wall shows right now: countdown until the target, then the card.

    The sim tool calls `render(now, target, label)` on any renderer module; the
    three 128x64 screens are picked explicitly via `--screen` there, because
    they are not one thing that happens to change over time.
    """
    return render_countdown(now, target, label)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("which", nargs="?", default="all", choices=("all", "countdown", "reached", "gamecast"))
    ap.add_argument("out", nargs="?", default="/tmp/wall4")
    ap.add_argument("--target", default=None, help="ISO8601 target with UTC offset")
    ap.add_argument("--label", default="", help="event label for the countdown/reached screens")
    ap.add_argument("--tz", default=None, help="IANA timezone for a naive --target")
    a = ap.parse_args()
    target = None
    if a.which in ("all", "countdown"):
        if not a.target:
            ap.error("--target is required for countdown screens")
        target = parse_target(a.target, a.tz)
    made = {}
    if a.which in ("all", "countdown"):
        made["countdown"] = render_countdown(target=target, label=a.label)
    if a.which in ("all", "reached"):
        made["reached"] = render_reached(a.label)
    if a.which in ("all", "gamecast"):
        made["gamecast"] = render_gamecast()
    for name, img in made.items():
        path = f"{a.out}-{name}.png"
        img.save(path)
        print("wrote", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

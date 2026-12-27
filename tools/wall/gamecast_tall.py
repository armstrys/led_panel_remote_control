"""Live NFL gamecast for the 4-panel vertical wall (64x128).

Same data as nflgamecast.py, laid out for a tall canvas and a fuller palette:

    0..3     team-colour gradient strip            away hue -> home hue
    5..35    away row   colour bar, abbr, big score
    37..67   home row   colour bar, abbr, big score
    70..82   period + clock, on a coloured band
    84..101  field strip, ball spotted
    103..112 down & distance
    114..120 win probability, both sides labelled
    122..127 win probability bar

Colours come from the teams themselves (lifted so gamma 2.6 does not crush
them), plus a gold accent for the game clock. Nothing here knows about panel
flips; the server still gamma-corrects, dithers and quantizes.
"""

from __future__ import annotations

import json
import sys

from nflgamecast import WHITE, Game, Team, fetch, hexcolor, lift, quarter
from PIL import Image, ImageDraw, ImageFont

W, H = 64, 128
GOLD = (255, 200, 40)
DIM = (190, 190, 190)

# Turf: authored as RGB332 levels (r 0-7, g 0-7, b 0-3) with the server's gamma
# 2.6 inverted, exactly like countdown_tall.lvl(). A raw byte green such as
# (0, 120, 0) is gamma-crushed to near-black on the glass.
def _lvl(r: float, g: float, b: float) -> tuple[int, int, int]:
    return (
        round(255 * (max(0.0, min(7.0, r)) / 7) ** (1 / 2.6)),
        round(255 * (max(0.0, min(7.0, g)) / 7) ** (1 / 2.6)),
        round(255 * (max(0.0, min(3.0, b)) / 3) ** (1 / 2.6)),
    )


TURF = _lvl(0, 3, 0)  # b=0: any blue at all turns the grass teal
TURF_LINE = _lvl(1, 5, 0)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def text(
    img: Image.Image, x: int, y: int, s: str, size: int = 10, fill=WHITE, align="l"
) -> int:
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


def mix(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def strip(img: Image.Image, a: tuple, b: tuple, h: int = 4) -> None:
    d = ImageDraw.Draw(img)
    for x in range(W):
        d.line([(x, 0), (x, h - 1)], fill=mix(a, b, x / (W - 1)))


def team_row(
    img: Image.Image, y: int, team: Team, side: str, prob: int | None = None
) -> None:
    """Colour bar, abbreviation on the outer edge, big score in the same team
    hue. Abbr sits on its own line above the score so nothing can collide;
    side='r' draws right-aligned text rather than flipping the bitmap (a flip
    would mirror the glyphs)."""
    d = ImageDraw.Draw(img)
    if side == "l":
        d.rectangle([0, y, 5, y + 33], fill=team.color)
        d.rectangle([5, y, 6, y + 33], fill=mix(team.color, (0, 0, 0), 0.55))
        label = f"{team.abbr} {prob}%" if prob is not None else team.abbr
        text(img, 9, y, label, size=12, fill=team.color)
        text(
            img,
            W - 2,
            y + 9,
            str(team.score),
            size=30,
            fill=mix(team.color, WHITE, 0.75),
            align="r",
        )
    else:
        d.rectangle([W - 6, y, W - 1, y + 33], fill=team.color)
        d.rectangle([W - 7, y, W - 6, y + 33], fill=mix(team.color, (0, 0, 0), 0.55))
        label = f"{team.abbr} {prob}%" if prob is not None else team.abbr
        text(img, W - 9, y, label, size=12, fill=team.color, align="r")
        text(img, 2, y + 9, str(team.score), size=30, fill=mix(team.color, WHITE, 0.75))


def chroma(img: Image.Image, y: int, top: tuple, bot: tuple) -> None:
    """A thin band that blends two club colours — the 'who is playing' signal."""
    d = ImageDraw.Draw(img)
    for i in range(4):
        d.line([(0, y + i), (W - 1, y + i)], fill=mix(top, bot, i / 3))


def draw_field(img: Image.Image, g: Game, y: int, h: int) -> None:
    d = ImageDraw.Draw(img)
    off = g.home if g.possession == g.home.team_id else g.away
    dfn = g.away if off is g.home else g.home
    # turf: a green authored as an RGB332 level (b=1, r=0) — a raw (0,120,0)
    # byte green gets crushed to near-black by the server's gamma 2.6
    d.rectangle([4, y, W - 5, y + h], fill=TURF)
    d.rectangle([0, y, 3, y + h], fill=off.color)
    d.rectangle([W - 4, y, W - 1, y + h], fill=dfn.color)
    d.rectangle([4, y, W - 5, y + h], outline=TURF_LINE)
    for i in range(1, 10):
        x = 4 + round((W - 9) * i / 10)
        d.line([(x, y + 2), (x, y + h - 2)], fill=TURF_LINE)
    for i in range(1, 20):
        if i % 2:
            x = 4 + round((W - 9) * i / 20)
            d.line([(x, y + 5), (x, y + h - 5)], fill=(70, 70, 70))
    if g.yardline is not None:
        bx = 4 + round((W - 9) * max(0, min(100, g.yardline)) / 100)
        d.rectangle([bx - 1, y + 1, bx + 1, y + h - 1], fill=(255, 255, 0))


def render(now=None, g: Game | None = None) -> Image.Image:
    # sim.py calls render(now); the loop passes a Game. Fall back to the demo.
    if g is None:
        g = now if isinstance(now, Game) else demo()
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)

    strip(img, g.away.color, g.home.color)

    ht = round((g.win_home or 0) * 100)
    hw = None if g.win_home is None else ht
    aw = None if g.win_home is None else 100 - ht
    team_row(img, 6, g.away, "l", aw)
    chroma(img, 38, g.away.color, g.home.color)
    team_row(img, 43, g.home, "r", hw)

    band = 76
    # the band is the two club colours darkened, so gold text on it stays legible
    d.rectangle(
        [0, band, W - 1, band + 11],
        fill=mix(mix(g.away.color, g.home.color, 0.5), (0, 0, 0), 0.72),
    )
    if g.state == "post":
        text(img, W // 2, band, "FINAL", size=13, fill=GOLD, align="c")
    elif g.state == "pre":
        text(img, W // 2, band, "KICKOFF", size=13, fill=GOLD, align="c")
    else:
        text(
            img, W // 2, band, f"{quarter(g)}  {g.clock}", size=13, fill=GOLD, align="c"
        )

    draw_field(img, g, 90, 14)

    if g.down:
        text(
            img,
            1,
            106,
            f"{['1st', '2nd', '3rd', '4th'][g.down - 1]} & {g.distance}",
            size=13,
            fill=GOLD,
        )
    elif g.drive:
        text(img, 1, 107, g.drive[:14], size=10, fill=DIM)

    p = g.win_home
    if p is not None:
        split = max(1, min(W - 3, round((W - 2) * p)))
        d.rectangle([0, 124, split, H - 1], fill=g.home.color)
        d.rectangle([split + 1, 124, W - 1, H - 1], fill=g.away.color)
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


def main() -> int:
    args = sys.argv[1:]
    if "--demo" in args or not args:
        g = demo()
    else:
        g = fetch(args[0])
        if g is None:
            print(f"no game for {args[0]}")
            return 1
    out = next((a for a in args if a.endswith(".png")), "/tmp/gamecast-tall.png")
    render(g).save(out)
    print(json.dumps({k: str(v) for k, v in g.__dict__.items()}, indent=1)[:400])
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Live NFL gamecast for the LED wall (64x64).

Reads the ESPN NFL scoreboard for one team and draws:

    0..21   scoreboard   CIN 27  Q3 6:05  16 IND
    23..41  field strip  offense driving left->right, ball spotted
    43..53  down & distance + ball on
    55..63  win probability bar

Everything is drawn for the viewer (no panel flips here); the server still
gamma-corrects, dithers and quantizes to RGB332.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass

import httpx
from PIL import Image, ImageDraw, ImageFont

W, H = 64, 64
ESPN = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"

WHITE = (255, 255, 255)
DIM = (150, 150, 150)
DARK = (140, 140, 140)   # grey lines must sit above gamma 2.6's ~33% floor or they vanish


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def text(img: Image.Image, x: int, y: int, s: str, size: int = 10, fill=WHITE, align="l") -> int:
    """Hard-edged text; returns the width drawn. align: l, c, r."""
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


def hexcolor(s: str) -> tuple:
    try:
        return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))
    except Exception:  # noqa: BLE001 - a bad feed must not kill the renderer
        return WHITE


def lift(c: tuple, floor: int = 70) -> tuple:
    """Scale a team color to full brightness, then floor it: gamma 2.6 crushes
    anything below ~33% of full scale to black."""
    m = max(c) or 1
    scaled = tuple(round(v * 255 / m) for v in c)
    return tuple(max(floor, v) for v in scaled)


@dataclass
class Team:
    abbr: str
    score: int
    color: tuple
    team_id: str = ""


@dataclass
class Game:
    away: Team
    home: Team
    period: int
    clock: str
    state: str
    down: int | None
    distance: int | None
    possession: str | None
    yardline: int | None
    possession_text: str | None
    drive: str | None
    last_play: str | None
    win_home: float | None


def fetch(team: str) -> Game | None:
    data = httpx.get(ESPN, timeout=15).json()
    for e in data.get("events", []):
        comp = e["competitions"][0]
        if team.upper() not in [c["team"]["abbreviation"] for c in comp["competitors"]]:
            continue
        teams = {}
        for c in comp["competitors"]:
            t = c["team"]
            teams[c["homeAway"]] = Team(
                abbr=t["abbreviation"],
                score=int(c.get("score") or 0),
                color=lift(hexcolor(t.get("color", ""))),
                team_id=str(t.get("id", "")),
            )
        sit = comp.get("situation") or {}
        lp = sit.get("lastPlay") or {}
        return Game(
            away=teams["away"],
            home=teams["home"],
            period=int(e["status"].get("period") or 0),
            clock=e["status"].get("displayClock", ""),
            state=e["status"]["type"]["state"],
            down=sit.get("down"),
            distance=sit.get("distance"),
            possession=sit.get("possession"),
            yardline=sit.get("yardLine"),
            possession_text=sit.get("possessionText"),
            drive=(lp.get("drive") or {}).get("description"),
            last_play=lp.get("text"),
            win_home=(lp.get("probability") or {}).get("homeWinPercentage"),
        )
    return None


def quarter(g: Game) -> str:
    if g.state == "pre":
        return "PRE"
    if g.state == "post":
        return "FINAL"
    return f"Q{g.period}"


def draw_scoreboard(img: Image.Image, g: Game) -> None:
    d = ImageDraw.Draw(img)
    # team accent bars at the outer edges
    d.rectangle([0, 0, 1, 21], fill=g.away.color)
    d.rectangle([W - 2, 0, W - 1, 21], fill=g.home.color)
    text(img, 4, 0, g.away.abbr, size=10)
    text(img, W - 4, 0, g.home.abbr, size=10, align="r")
    text(img, 3, 9, str(g.away.score), size=20)
    text(img, W - 3, 9, str(g.home.score), size=20, align="r")
    text(img, W // 2, 3, quarter(g), size=10, fill=DIM, align="c")
    if g.state == "in":
        text(img, W // 2, 13, g.clock, size=10, fill=WHITE, align="c")


def draw_field(img: Image.Image, g: Game) -> None:
    """Offense always drives left->right: left end zone is its own goal."""
    d = ImageDraw.Draw(img)
    top, bot = 26, 42
    off = g.home if g.possession == g.home.team_id else g.away
    dfn = g.away if off is g.home else g.home
    # end zones
    d.rectangle([0, top, 3, bot], fill=off.color)
    d.rectangle([W - 4, top, W - 1, bot], fill=dfn.color)
    d.rectangle([0, top, W - 1, bot], outline=DARK)
    # yard lines each 10, hash marks each 5
    for i in range(1, 10):
        x = 4 + round((W - 9) * i / 10)
        d.line([(x, top + 2), (x, bot - 2)], fill=DARK)
    for i in range(1, 20):
        if i % 2:
            x = 4 + round((W - 9) * i / 20)
            d.line([(x, top + 6), (x, bot - 6)], fill=(40, 40, 40))
    # the ball, spotted at yardline/100 of the field
    if g.yardline is not None:
        bx = 4 + round((W - 9) * max(0, min(100, g.yardline)) / 100)
        d.rectangle([bx - 1, top + 1, bx + 1, bot - 1], fill=WHITE)


def draw_situation(img: Image.Image, g: Game) -> None:
    if g.down:
        text(img, 1, 42, f"{['1st','2nd','3rd','4th'][g.down - 1]} & {g.distance}", size=12)


def draw_probability(img: Image.Image, g: Game) -> None:
    d = ImageDraw.Draw(img)
    p = g.win_home
    if p is None:
        if g.drive:
            text(img, 1, 54, g.drive[:11], size=8, fill=DIM)
        return
    text(img, 1, 53, f"{g.home.abbr} {round(p * 100)}%", size=10)
    y = 62
    split = max(1, min(W - 3, round((W - 2) * p)))
    d.rectangle([0, y, split, H - 1], fill=g.home.color)
    d.rectangle([split + 1, y, W - 1, H - 1], fill=g.away.color)


def render(g: Game) -> Image.Image:
    img = Image.new("RGB", (W, H), (0, 0, 0))
    draw_scoreboard(img, g)
    draw_field(img, g)
    draw_situation(img, g)
    draw_probability(img, g)
    return img


def main() -> int:
    team = sys.argv[1] if len(sys.argv) > 1 else "IND"
    out = sys.argv[2] if len(sys.argv) > 2 else "/tmp/gamecast.png"
    g = fetch(team)
    if g is None:
        print(f"no game for {team}")
        return 1
    render(g).save(out)
    print(json.dumps(g.__dict__, default=str))
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

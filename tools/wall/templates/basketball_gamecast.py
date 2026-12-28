"""Live basketball gamecast template for the 64x64 wall.

Reads an ESPN scoreboard (`--league womens-college-basketball` or any ESPN
basketball league slug) and draws a compact scoreboard:

    abbr   period / clock   abbr
    logo   score   score   logo

Everything is drawn for the viewer (no panel flips here); the server still
gamma-corrects, dithers and quantizes to RGB332.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from PIL import Image, ImageDraw, ImageFont

W, H = 64, 64
DEFAULT_LEAGUE = "womens-college-basketball"

WHITE = (255, 255, 255)
DIM = (150, 150, 150)
DARK = (140, 140, 140)


def font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def text(img: Image.Image, x: int, y: int, s: str, size: int = 10, fill=WHITE, align="l") -> int:
    """Hard-edged 1-bit text; returns width drawn."""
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
    except Exception:  # noqa: BLE001
        return WHITE


def lift(c: tuple, floor: int = 70) -> tuple:
    """Scale a team colour to full brightness then floor it above gamma's floor."""
    m = max(c) or 1
    scaled = tuple(round(v * 255 / m) for v in c)
    return tuple(max(floor, v) for v in scaled)


@dataclass
class Team:
    abbr: str
    score: int
    color: tuple
    team_id: str = ""
    logo_url: str = ""


@dataclass
class Game:
    away: Team
    home: Team
    period: int
    clock: str
    state: str
    league: str = DEFAULT_LEAGUE


def scoreboard_url(league: str = DEFAULT_LEAGUE) -> str:
    return (
        "https://site.api.espn.com/apis/site/v2/sports/basketball/"
        f"{league}/scoreboard"
    )


def fetch(
    team: str | None = None,
    league: str = DEFAULT_LEAGUE,
    client=None,
) -> Game | None:
    """The live game (else upcoming, else final) for `team` or the league."""
    get = client.get if client is not None else httpx.get
    r = get(scoreboard_url(league), timeout=15)
    r.raise_for_status()
    data = r.json()
    candidates = []
    for e in data.get("events", []):
        comp = e["competitions"][0]
        competitors = {c["homeAway"]: c for c in comp["competitors"]}
        if "away" not in competitors or "home" not in competitors:
            continue
        if team and team.upper() not in [
            competitors[side]["team"]["abbreviation"].upper() for side in ("away", "home")
        ]:
            continue
        teams = {}
        for side in ("away", "home"):
            c = competitors[side]
            t = c["team"]
            logos = t.get("logos") or t.get("logo")
            logo_url = ""
            if isinstance(logos, list) and logos:
                logo_url = logos[0].get("href", "")
            elif isinstance(logos, str):
                logo_url = logos
            teams[side] = Team(
                abbr=t["abbreviation"],
                score=int(c.get("score") or 0),
                color=lift(hexcolor(t.get("color", ""))),
                team_id=str(t.get("id", "")),
                logo_url=logo_url,
            )
        state = e["status"]["type"]["state"]
        priority = {"in": 0, "pre": 1, "post": 2}.get(state, 3)
        candidates.append((priority, Game(
            away=teams["away"],
            home=teams["home"],
            period=int(e["status"].get("period") or 0),
            clock=e["status"].get("displayClock", ""),
            state=state,
            league=league,
        )))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def period(g: Game) -> str:
    if g.state == "pre":
        return "PRE"
    if g.state == "post":
        return "FINAL"
    if g.period > 4:
        return "OT"
    return f"Q{g.period}"


def render(g: Game, icons: dict | None = None) -> Image.Image:
    """Draw one 64x64 frame; `icons` maps team abbr -> prepared RGB image."""
    icons = icons or {}
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    # team accent bars at the outer edges
    d.rectangle([0, 0, 1, 21], fill=g.away.color)
    d.rectangle([W - 2, 0, W - 1, 21], fill=g.home.color)
    text(img, 4, 0, g.away.abbr, size=10)
    text(img, W - 4, 0, g.home.abbr, size=10, align="r")
    text(img, W // 2, 2, period(g), size=10, fill=DIM, align="c")
    if g.state == "in":
        text(img, W // 2, 12, g.clock, size=10, fill=WHITE, align="c")

    away_icon = icons.get(g.away.abbr)
    home_icon = icons.get(g.home.abbr)
    if away_icon is not None:
        img.paste(away_icon, (2, 24))
        score_x = 22
    else:
        score_x = 4
    if home_icon is not None:
        img.paste(home_icon, (W - 2 - home_icon.width, 24))
        home_score_x = W - 22
    else:
        home_score_x = W - 4
    text(img, score_x, 22, str(g.away.score), size=22)
    text(img, home_score_x, 22, str(g.home.score), size=22, align="r")
    if g.state == "post":
        text(img, W // 2, 50, "FINAL", size=10, fill=DIM, align="c")
    elif g.state == "pre":
        text(img, W // 2, 50, g.clock or "TIP", size=10, fill=DIM, align="c")
    elif g.period > 4:
        text(img, W // 2, 50, "OVERTIME", size=9, fill=DIM, align="c")
    return img

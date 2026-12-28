"""Basketball gamecast moved into tools/wall: logos, template, final guard."""

import sys
from pathlib import Path

import pytest
from PIL import Image

WALL = Path(__file__).resolve().parents[2] / "tools" / "wall"
sys.path.insert(0, str(WALL))

import logos  # noqa: E402
from templates import basketball_gamecast as template  # noqa: E402
import basketball_gamecast as service  # noqa: E402


def test_dark_variant_swaps_espn_500_path_and_leaves_others():
    url = "https://a.espncdn.com/i/teamlogos/ncaa/500/333.png"
    assert logos.dark_variant(url) == "https://a.espncdn.com/i/teamlogos/ncaa/500-dark/333.png"
    assert logos.dark_variant("https://example.com/logo.png") == "https://example.com/logo.png"


def test_logo_prep_crops_padding_centres_and_brightens_gamma():
    # A 20x10 transparent canvas with a 6x4 mid-tone crest off-centre.
    src = Image.new("RGBA", (20, 10), (0, 0, 0, 0))
    for x in range(2, 8):
        for y in range(3, 7):
            src.putpixel((x, y), (80, 60, 20, 255))
    out = logos.prep(src, size=12)
    assert out.size == (12, 12) and out.mode == "RGB"
    # crop + square + resize: the mark fills the tile, not an 80% margin
    assert out.getpixel((0, 0)) == (0, 0, 0)
    assert max(out.getpixel((6, 6))) > 120
    # pre-inverted gamma makes the mid-tone brighter than the raw byte value
    assert max(logos.pre_invert_gamma(src).getpixel((4, 4))) > 80


def test_template_fetch_prefers_live_game_and_reads_logo_url():
    feed = {
        "events": [
            {
                "status": {"period": 4, "displayClock": "0:00",
                           "type": {"state": "post"}},
                "competitions": [{"competitors": [
                    {"homeAway": "away", "score": "70",
                     "team": {"abbreviation": "LSU", "color": "461d7c", "id": "1",
                              "logos": [{"href": "https://x/500/1.png"}]}},
                    {"homeAway": "home", "score": "61",
                     "team": {"abbreviation": "ALA", "color": "9e1b32", "id": "2"}},
                ]}],
            },
            {
                "status": {"period": 3, "displayClock": "4:12",
                           "type": {"state": "in"}},
                "competitions": [{"competitors": [
                    {"homeAway": "away", "score": "55",
                     "team": {"abbreviation": "LSU", "color": "461d7c", "id": "1",
                              "logos": [{"href": "https://x/500/1.png"}]}},
                    {"homeAway": "home", "score": "50",
                     "team": {"abbreviation": "ALA", "color": "9e1b32", "id": "2"}},
                ]}],
            },
        ]
    }

    class Reply:
        def raise_for_status(self):
            return None

        def json(self):
            return feed

    class Client:
        def __init__(self):
            self.urls = []

        def get(self, url, timeout=None):
            self.urls.append(url)
            return Reply()

    client = Client()
    game = template.fetch("LSU", "womens-college-basketball", client=client)
    assert game.state == "in" and game.period == 3 and game.clock == "4:12"
    assert "womens-college-basketball" in client.urls[0]
    assert game.away.logo_url == "https://x/500/1.png"

    icon = Image.new("RGB", (20, 20), (200, 100, 50))
    img = template.render(game, icons={"LSU": icon})
    assert img.size == (64, 64)


class FakeGame:
    def __init__(self, state, period=3, clock="4:12"):
        team = template.Team("LSU", 55, (255, 255, 0), "1")
        other = template.Team("ALA", 50, (255, 0, 0), "2")
        self.away, self.home = team, other
        self.state, self.period, self.clock = state, period, clock


class FakeRenderer:
    def __init__(self, games):
        self.games = list(games)

    def fetch(self, team, league):
        return self.games.pop(0) if self.games else self.games

    def render(self, game, icons=None):
        return Image.new("RGB", (64, 64), (0, 0, 0))


def test_service_started_after_final_exits_without_claiming_or_publishing(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "claim", lambda *a, **k: calls.append(("claim", a)))
    monkeypatch.setattr(service, "withdraw", lambda name: calls.append(("withdraw", name)))
    monkeypatch.setattr(service.publish, "publish", lambda *a, **k: calls.append(("publish", a)))
    rc = service.run(
        device="probe", renderer=FakeRenderer([FakeGame("post")]),
        sleep=lambda s: None, final_hold=0,
    )
    assert rc == 0
    assert not any(kind == "claim" for kind, _ in calls)
    assert not any(kind == "publish" for kind, _ in calls)
    assert ("withdraw", "gamecast") in calls


def test_service_holds_live_game_then_exits_after_final(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "claim", lambda *a, **k: calls.append(("claim", a[1])))
    monkeypatch.setattr(service, "withdraw", lambda name: calls.append(("withdraw", name)))
    monkeypatch.setattr(service.publish, "publish", lambda *a, **k: calls.append(("publish", a[0])))
    rc = service.run(
        device="probe", renderer=FakeRenderer([FakeGame("in"), FakeGame("post")]),
        sleep=lambda s: None, final_hold=0,
    )
    assert rc == 0
    assert calls.count(("claim", "basketball")) == 1
    assert ("publish", "/tmp/basketball-gamecast-live.png") in calls
    assert calls[-1] == ("withdraw", "gamecast")

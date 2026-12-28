"""Basketball gamecast service for the wall (ESPN scoreboard -> playlist -> claim).

    uv run --with httpx --with pillow --with numpy python basketball_gamecast.py \\
        --league womens-college-basketball --device probe --playlist basketball

Publishes without assigning: `switchboard.py` owns assignment and follows the
service's p100 claim while a game is live. A game that goes final is held for
`--final-hold` seconds, then the claim is withdrawn and the service exits 0.
The unit uses `Restart=on-failure`: a service started after the game is already
final must exit without claiming (`saw_live`), not restart-loop on the final
board every few seconds.
"""

from __future__ import annotations

import argparse
import hashlib
import time

import publish
from claims import claim, withdraw
from templates import basketball_gamecast as default_renderer

PRIORITY = 100  # live game outranks the countdown (80)
TTL_S = 90
CLAIM_NAME = "gamecast"


def fetch(team: str | None = None, league: str = default_renderer.DEFAULT_LEAGUE, client=None):
    return default_renderer.fetch(team, league, client=client)


def render(game, icons=None):
    return default_renderer.render(game, icons=icons)


def _load_icons(game, cache: dict) -> dict:
    import logos

    icons = {}
    for team in (game.away, game.home):
        url = getattr(team, "logo_url", "")
        if not url:
            continue
        if url not in cache:
            cache[url] = logos.fetch(url, size=20)
        if cache[url] is not None:
            icons[team.abbr] = cache[url]
    return icons


def run(
    team: str | None = None,
    league: str = default_renderer.DEFAULT_LEAGUE,
    device: str = "probe",
    playlist: str = "basketball",
    interval: float = 10.0,
    hold_ms: int = 12000,
    final_hold: float = 300.0,
    renderer=default_renderer,
    sleep=time.sleep,
    clock=time.time,
    ttl_s: float = TTL_S,
) -> int:
    last = None
    saw_live = False
    final_since = None
    icons_cache: dict = {}
    while True:
        try:
            game = renderer.fetch(team, league)
        except Exception as exc:  # noqa: BLE001 - keep the loop alive through feed blips
            print("fetch error:", exc, flush=True)
            sleep(interval)
            continue

        if game is None:
            withdraw(CLAIM_NAME)
            final_since = None
            print(f"no {league} game on the board right now", flush=True)
            sleep(interval)
            continue

        if game.state == "post" and not saw_live:
            # Started after the game was already final: never claim or the
            # switchboard would bounce back to the final board forever.
            withdraw(CLAIM_NAME)
            print("game already final; stepped aside without claiming", flush=True)
            return 0

        if game.state == "post":
            if final_since is None:
                final_since = clock()
            held = clock() - final_since
            if held >= final_hold:
                withdraw(CLAIM_NAME)
                print(f"final held {int(held)}s; stepped aside", flush=True)
                return 0
        else:
            final_since = None
            if game.state == "in":
                saw_live = True

        try:
            # Claim every tick (TTL) so the wall keeps this playlist while the
            # game is live; publish without assigning - switchboard.py owns it.
            claim(
                CLAIM_NAME,
                playlist,
                PRIORITY,
                ttl_s,
                note=f"{league} {game.away.abbr}-{game.home.abbr} {game.state}",
            )
            icons = _load_icons(game, icons_cache)
            try:
                img = renderer.render(game, icons=icons)
            except TypeError:  # a renderer with the one-argument signature
                img = renderer.render(game)
            digest = hashlib.sha256(img.tobytes()).hexdigest()
            if digest != last:
                tmp = "/tmp/basketball-gamecast-live.png"
                img.save(tmp)
                publish.publish(
                    tmp, playlist, device, hold_ms, "gamecast", assign=False
                )
                last = digest
                print(
                    f"{game.away.abbr} {game.away.score} - "
                    f"{game.home.score} {game.home.abbr} "
                    f"{default_renderer.period(game)} {game.clock}",
                    flush=True,
                )
        except Exception as exc:  # noqa: BLE001 - keep the loop alive; wall keeps last clip
            print("loop error:", exc, flush=True)
        sleep(interval)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--league", default=default_renderer.DEFAULT_LEAGUE)
    ap.add_argument("--team", default=None)
    ap.add_argument("--device", default="probe")
    ap.add_argument("--playlist", default="basketball")
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--hold-ms", type=int, default=12000)
    ap.add_argument("--final-hold", type=float, default=300.0,
                    help="seconds to hold the final board before stepping aside")
    ap.add_argument("--ttl", type=float, default=TTL_S)
    a = ap.parse_args(argv)
    return run(
        team=a.team,
        league=a.league,
        device=a.device,
        playlist=a.playlist,
        interval=a.interval,
        hold_ms=a.hold_ms,
        final_hold=a.final_hold,
        ttl_s=a.ttl,
    )


if __name__ == "__main__":
    raise SystemExit(main())

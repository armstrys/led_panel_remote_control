"""Keep the wall current: re-render the gamecast and publish only when it changes.

    uv run python gamecast_loop.py --team IND --device probe

Every `--interval` seconds it fetches the scoreboard, draws the frame, and
publishes it if the rendered bytes differ from what it last published (so a
quiet game costs one poll and no upload). The board picks the new clip up at
its next clip boundary.
"""

from __future__ import annotations

import argparse
import hashlib
import time

import nflgamecast
import publish
from claims import claim
from claims import withdraw as claim_off

PRIORITY = 100  # a live game outranks the countdown (80)
TTL_S = 90  # three missed ticks (interval 10) before the claim lapses


def run(
    team: str, device: str, playlist: str, interval: float, hold_ms: int, renderer
) -> None:
    last = None
    while True:
        try:
            game = renderer.fetch(team)
            if game is None:
                claim_off("gamecast")
                print(f"no {team} game on the board right now", flush=True)
            else:
                # Claim every tick (TTL) so the wall keeps this playlist while
                # the game is live; publish without assigning - switchboard.py
                # owns assignment, so the next service can resume when we go quiet.
                claim(
                    "gamecast", playlist, PRIORITY, TTL_S, note=f"{team} {game.state}"
                )
                img = renderer.render(game)
                digest = hashlib.sha256(img.tobytes()).hexdigest()
                if digest != last:
                    tmp = "/tmp/gamecast-live.png"
                    img.save(tmp)
                    publish.publish(
                        tmp, playlist, device, hold_ms, "gamecast", assign=False
                    )
                    last = digest
                    print(
                        f"{game.away.abbr} {game.away.score} - {game.home.score} {game.home.abbr} "
                        f"Q{game.period} {game.clock} | {game.down} & {game.distance} @ {game.yardline} "
                        f"| wp {game.win_home}",
                        flush=True,
                    )
                if game.state == "post":
                    claim_off("gamecast")
        except Exception as exc:  # noqa: BLE001 - keep the loop alive; the wall keeps the last clip
            print("loop error:", exc, flush=True)
        time.sleep(interval)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", default="IND")
    ap.add_argument("--device", default="probe")
    ap.add_argument("--playlist", default="gamecast")
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--hold-ms", type=int, default=12000)
    ap.add_argument(
        "--variant",
        choices=("64x64", "64x128"),
        default="64x64",
        help="which renderer to drive; 64x128 is the 4-panel vertical wall",
    )
    a = ap.parse_args()
    renderer = nflgamecast if a.variant == "64x64" else __import__("gamecast_tall")
    run(a.team, a.device, a.playlist, a.interval, a.hold_ms, renderer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

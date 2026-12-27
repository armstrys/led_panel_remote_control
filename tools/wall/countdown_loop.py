"""Keep the wall showing a New Year countdown, updating as the clock ticks.

    uv run python countdown_loop.py --interval 10 --hold-ms 5000

Renders countdown.py, publishes only when the picture's pixels change, and
renews a claim every tick so switchboard.py keeps the wall on this playlist.
Publishing does NOT assign the device: the switchboard owns assignment, so a
gamecast can preempt the countdown without the two of them fighting.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import time

from claims import claim, withdraw
from publish import publish

PRIORITY = 80  # date-driven event: below a live game, above an ambient clock
# The wall shows HAPPY NEW YEAR for a few hours after midnight, then this
# service steps aside so the next thing (a morning board?) can take the wall.
GRACE_S = 6 * 3600


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--playlist", default="countdown")
    ap.add_argument("--interval", type=float, default=10)
    ap.add_argument("--hold-ms", type=int, default=5000)
    ap.add_argument("--ttl", type=float, default=120)
    ap.add_argument(
        "--variant",
        choices=("64x64", "64x128"),
        default="64x64",
        help="which renderer to drive; 64x128 is the 4-panel vertical wall",
    )
    a = ap.parse_args()

    if a.variant == "64x128":
        import countdown_tall as renderer
    else:
        import countdown as renderer
    TARGET, render = renderer.TARGET, renderer.render

    last = ""
    while True:
        # After the new year has had its few hours, stop claiming the wall: the
        # claim lapses and the switchboard moves on to whatever is next.
        if time.time() > TARGET.timestamp() + GRACE_S:
            withdraw("countdown")
            print("new year passed; stepping aside", flush=True)
            return 0

        # Claim first: even if rendering or publishing fails, the wall still
        # knows this service wants the playlist and is alive.
        try:
            claim("countdown", a.playlist, PRIORITY, a.ttl, note=f"{a.hold_ms}ms hold")
        except Exception as exc:  # noqa: BLE001 - keep ticking through a claim failure
            print(f"{time.strftime('%H:%M:%S')} claim failed: {exc}", flush=True)

        img = render()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        digest = hashlib.sha256(buf.getvalue()).hexdigest()[:16]
        if digest != last:
            path = f"/tmp/countdown-{digest}.png"
            img.save(path)
            try:
                cid = publish(
                    path, a.playlist, "--claimed", a.hold_ms, "countdown", assign=False
                )
                print(
                    f"{time.strftime('%H:%M:%S')} published {digest} {cid}", flush=True
                )
                last = digest
            except Exception as exc:  # noqa: BLE001 - keep ticking through a server blip
                print(f"{time.strftime('%H:%M:%S')} publish failed: {exc}", flush=True)
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())

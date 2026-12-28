"""Keep the wall showing a countdown, updating as the clock ticks.

    uv run python countdown_loop.py --target 2030-06-01T12:00:00+00:00 \
        --label LAUNCH --level 0.6 --interval 10 --hold-ms 5000

Renders countdown.py (or countdown_tall.py with --variant 64x128), scales the
image in RGB332 level space, publishes only when the picture's pixels change,
and renews a claim every tick so switchboard.py keeps the wall on this playlist.
Publishing does NOT assign the device: the switchboard owns assignment, so a
gamecast can preempt the countdown without the two of them fighting.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import sys
import time
from pathlib import Path

from claims import claim, withdraw
from countdown import parse_target
from publish import publish

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "led-panel-publish" / "scripts"))
from dim import scale_levels  # noqa: E402

PRIORITY = 80  # date-driven event: below a live game, above an ambient clock


def render_frame(renderer, target, label: str, level: float):
    return scale_levels(renderer.render(target=target, label=label), level)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="ISO8601 target with UTC offset")
    ap.add_argument("--label", default="COUNTDOWN", help="event label on the frame")
    ap.add_argument("--tz", default=None, help="IANA timezone for a naive --target")
    ap.add_argument("--grace-min", type=float, default=0, help="hold after the target, then withdraw")
    ap.add_argument("--level", type=float, default=1.0, help="dim in RGB332 level space (0..1)")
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
    try:
        target = parse_target(a.target, a.tz)
    except ValueError as exc:
        ap.error(str(exc))
    if not 0.0 <= a.level <= 1.0:
        ap.error("--level must be within 0.0-1.0")
    if a.grace_min < 0:
        ap.error("--grace-min must be >= 0")

    if a.variant == "64x128":
        import countdown_tall as renderer
    else:
        import countdown as renderer

    deadline = target.timestamp() + a.grace_min * 60
    last = ""
    while True:
        # Once the target plus grace has passed, stop claiming the wall: the
        # claim lapses and the switchboard moves on to whatever is next.
        if time.time() > deadline:
            withdraw(a.playlist)
            print("target passed; stepping aside", flush=True)
            return 0

        # Claim first: even if rendering or publishing fails, the wall still
        # knows this service wants the playlist and is alive.
        try:
            claim(a.playlist, a.playlist, PRIORITY, a.ttl, note=f"{a.hold_ms}ms hold")
        except Exception as exc:  # noqa: BLE001 - keep ticking through a claim failure
            print(f"{time.strftime('%H:%M:%S')} claim failed: {exc}", flush=True)

        img = render_frame(renderer, target, a.label, a.level)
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

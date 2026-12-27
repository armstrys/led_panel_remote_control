"""The one process allowed to call `assign` on the wall.

    uv run python switchboard.py --device probe --interval 5 --fallback testcard-64

Every tick: read the live claims (claims.py), pick a winner, and assign that
winner's playlist to the device *only if it differs from what the device is
already showing*. One HTTP write per actual change; a quiet tick is a GET.

Nobody else calls assign. A service publishes its playlist and renews its
claim; the loop does this:

    claim("countdown", "countdown", priority=80, ttl_s=90)   # every tick
    pub.show(image, "countdown", "countdown", hold_ms=5000)

so a service that dies lets its claim expire and the wall falls back by itself.
The switchboard is deliberately dumb: no priority logic of its own, no
scheduling, no knowledge of what any service draws.
"""

from __future__ import annotations

import argparse
import os
import time

import claims
import httpx

SERVER = os.environ.get("LED_SERVER") or os.environ.get("SERVER_URL", "http://127.0.0.1:8090")
TOKEN = os.environ.get("LED_PUBLISH_TOKEN") or os.environ.get("PUBLISH_TOKEN", "")


def device_assignment(client: httpx.Client, device: str) -> dict | None:
    r = client.get(f"{SERVER}/api/v1/devices", headers={"Authorization": f"Bearer {TOKEN}"})
    r.raise_for_status()
    for d in r.json():
        if d["id"] == device:
            return d
    return None


def assign(client: httpx.Client, device: str, playlist: str) -> None:
    r = client.put(
        f"{SERVER}/api/v1/assign/device:{device}",
        headers={"Authorization": f"Bearer {TOKEN}"},
        json={"playlist": playlist},
    )
    r.raise_for_status()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="probe")
    ap.add_argument("--interval", type=float, default=5)
    ap.add_argument("--fallback", default=None, help="playlist to show when no claim is live")
    a = ap.parse_args()

    client = httpx.Client(timeout=20)
    last: str | None = None
    while True:
        try:
            w = claims.winner()
            want = w.playlist if w else a.fallback
            dev = device_assignment(client, a.device)
            current = (dev or {}).get("assignment")
            if want and want != current:
                assign(client, a.device, want)
                why = f"{w.name} p{w.priority}" if w else "fallback"
                print(f"{time.strftime('%H:%M:%S')} assign {a.device} -> {want} ({why})", flush=True)
            elif want != last:
                print(f"{time.strftime('%H:%M:%S')} settled on {want}", flush=True)
            last = want
        except Exception as exc:  # noqa: BLE001 - keep the loop alive; the wall keeps what it has
            print("switchboard error:", exc, flush=True)
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())

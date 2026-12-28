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


def _server_claims(client: httpx.Client) -> list[claims.Claim]:
    """Claims the server owns (human picks and mirrored service claims)."""
    try:
        r = client.get(f"{SERVER}/api/v1/claims")
        r.raise_for_status()
        return [
            claims.Claim(
                name=c["name"],
                playlist=c["playlist"],
                priority=int(c["priority"]),
                expires_at=c.get("expires_at"),
                note=c.get("note", ""),
            )
            for c in r.json()
        ]
    except Exception:  # noqa: BLE001 - an older server or a blip keeps local claims working
        return []


def _sync_local_claims(client: httpx.Client, live: list[claims.Claim]) -> None:
    """Mirror local service claims to the server so /manage can show them.

    Only claims with source='service' are touched: a manual claim from /manage
    is never overwritten or dropped here. Best effort; local files stay the
    source of truth for services.
    """
    if not TOKEN:
        return
    now = time.time()
    headers = {"Authorization": f"Bearer {TOKEN}"}
    names = set()
    for c in live:
        ttl = None if c.expires_at is None else c.expires_at - now
        if ttl is not None and ttl <= 0:
            continue
        names.add(c.name)
        try:
            client.put(
                f"{SERVER}/api/v1/claims/{c.name}",
                headers=headers,
                json={
                    "playlist": c.playlist,
                    "priority": c.priority,
                    "ttl_s": ttl,
                    "note": c.note,
                    "source": "service",
                },
            )
        except Exception:  # noqa: BLE001
            pass
    try:
        r = client.get(f"{SERVER}/api/v1/claims")
        for c in r.json() if r.status_code == 200 else []:
            if c.get("source") == "service" and c["name"] not in names:
                client.delete(f"{SERVER}/api/v1/claims/{c['name']}", headers=headers)
    except Exception:  # noqa: BLE001
        pass


def tick(client: httpx.Client, device: str, fallback: str | None, last: str | None = None) -> str | None:
    """One sweep: read the claims, assign the winner if it differs from the device.

    Local file claims and server claims (a /manage manual override) both count;
    the highest priority wins. A winner whose playlist the server does not know
    (a service that claimed before publishing, or one whose playlist was
    deleted) falls back rather than stalling the wall on the previous content
    until its TTL lapses.
    """
    local = claims.load()
    _sync_local_claims(client, local)
    w = claims.pick(local + _server_claims(client))
    want = w.playlist if w else fallback
    dev = device_assignment(client, device)
    current = (dev or {}).get("assignment")
    if want and want != current:
        why = f"{w.name} p{w.priority}" if w else "fallback"
        try:
            assign(client, device, want)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (400, 404) or not fallback or want == fallback:
                raise
            print(f"{time.strftime('%H:%M:%S')} {want} is unknown; falling back to {fallback}", flush=True)
            assign(client, device, fallback)
            want, why = fallback, "fallback (winner's playlist is unknown)"
        print(f"{time.strftime('%H:%M:%S')} assign {device} -> {want} ({why})", flush=True)
    elif want != last:
        print(f"{time.strftime('%H:%M:%S')} settled on {want}", flush=True)
    return want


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
            last = tick(client, a.device, a.fallback, last)
        except Exception as exc:  # noqa: BLE001 - keep the loop alive; the wall keeps what it has
            print("switchboard error:", exc, flush=True)
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())

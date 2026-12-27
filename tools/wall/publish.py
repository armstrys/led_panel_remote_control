"""Publish one image to the LED wall and clean up what it replaced.

    uv run python publish.py --device probe --playlist gamecast --image out.png

Uploads the image as new content, points the playlist at it, assigns the
playlist, then force-deletes the content the playlist used before (the server
never garbage-collects content rows, so a refreshing publisher would leak).
"""

from __future__ import annotations

import argparse
import os

import httpx

SERVER = os.environ.get("LED_SERVER") or os.environ.get("SERVER_URL", "http://127.0.0.1:8090")
TOKEN = os.environ.get("LED_PUBLISH_TOKEN") or os.environ.get("PUBLISH_TOKEN", "")


def auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def upload(path: str, name: str, client: httpx.Client) -> str:
    with open(path, "rb") as fh:
        r = client.post(
            f"{SERVER}/api/v1/content",
            headers=auth(),
            files={"file": (os.path.basename(path), fh, "image/png")},
            data={"name": name},
        )
    r.raise_for_status()
    return r.json()["id"]


def previous_content(playlist: str, client: httpx.Client) -> list[str]:
    r = client.get(f"{SERVER}/api/v1/playlists", headers=auth())
    r.raise_for_status()
    for p in r.json():
        if p["name"] == playlist:
            return [i["content_id"] for i in p["items"]]
    return []


def publish(
    path: str,
    playlist: str,
    device: str | None = None,
    hold_ms: int = 10000,
    name: str = "card",
    assign: bool = True,
    client: httpx.Client | None = None,
) -> str:
    """Upload, point the playlist at it, optionally assign, then clean up.

    `assign=False` publishes without touching the device: that is what a
    claimed service does, so that switchboard.py is the only thing that ever
    calls assign and two services can never fight over the wall.
    """
    if assign and not device:
        raise ValueError("assign=True needs a device")
    client = client or httpx.Client(timeout=20)
    old = previous_content(playlist, client)
    cid = upload(path, name, client)
    r = client.put(
        f"{SERVER}/api/v1/playlists/{playlist}",
        headers=auth(),
        json={"items": [{"content_id": cid, "duration_ms": hold_ms}]},
    )
    r.raise_for_status()
    if assign:
        r = client.put(
            f"{SERVER}/api/v1/assign/device:{device}",
            headers=auth(),
            json={"playlist": playlist},
        )
        r.raise_for_status()
    for stale in old:
        if stale != cid:
            client.delete(
                f"{SERVER}/api/v1/content/{stale}?force=true", headers=auth()
            )
    return cid


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--playlist", default="gamecast")
    ap.add_argument("--device", default="probe")
    ap.add_argument("--hold-ms", type=int, default=10000)
    ap.add_argument("--name", default="gamecast")
    a = ap.parse_args()
    print(publish(a.image, a.playlist, a.device, a.hold_ms, a.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

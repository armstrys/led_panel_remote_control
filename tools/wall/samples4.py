"""Publish the 128x64 (4-panel portrait) samples so the viewer can show them.

Registers a stand-in device row at the viewer geometry and uploads a sample
reel. Nothing here touches the real hardware device rows.

    uv run python samples4.py
"""

from __future__ import annotations

import os

import httpx
import wall4

SERVER = os.environ.get("LED_SERVER") or os.environ.get("SERVER_URL", "http://127.0.0.1:8090")
TOKEN = os.environ.get("LED_PUBLISH_TOKEN") or os.environ.get("PUBLISH_TOKEN", "")
DEVICE_TOKEN = os.environ.get("LED_DEVICE_TOKEN", "")
DEVICE = "wall4"
W, H = 128, 64
# (width, height) of one visible strip. The physical panel is 64x32 mounted on
# its side; the server can only express 0/180 flips today, so this stand-in
# registers the viewer geometry — one 32x64 strip per board.
PANEL_W, PANEL_H = 32, 64
ROTATIONS = "0,0,0,0"


def publish_auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def register_device(client: httpx.Client, device: str = DEVICE) -> None:
    r = client.get(
        f"{SERVER}/api/v1/device/{device}/manifest",
        params={
            "width": W,
            "height": H,
            "rotation": 0,
            "mirror": 0,
            "panel_width": PANEL_W,
            "panel_height": PANEL_H,
            "panel_rotations": ROTATIONS,
        },
        headers={"Authorization": f"Bearer {DEVICE_TOKEN}"},
    )
    r.raise_for_status()
    print("device", device, r.status_code, f"{W}x{H} panel {PANEL_W}x{PANEL_H}")


def upload(client: httpx.Client, path: str, name: str) -> str:
    with open(path, "rb") as fh:
        r = client.post(
            f"{SERVER}/api/v1/content",
            headers=publish_auth(),
            files={"file": (os.path.basename(path), fh, "image/png")},
            data={"name": name},
        )
    r.raise_for_status()
    return r.json()["id"]


def main() -> int:
    target = _at("2030-06-01T12:00:00+00:00")
    label = "LAUNCH"
    frames = [
        ("countdown-days", wall4.render_countdown(_at("2030-05-20T12:00:00+00:00"), target, label)),
        ("countdown-hours", wall4.render_countdown(_at("2030-06-01T07:30:00+00:00"), target, label)),
        ("countdown-minutes", wall4.render_countdown(_at("2030-06-01T11:45:00+00:00"), target, label)),
        ("countdown-reached", wall4.render_reached(label)),
        ("gamecast", wall4.render_gamecast()),
    ]

    with httpx.Client(timeout=20) as client:
        register_device(client)

        old = []
        r = client.get(f"{SERVER}/api/v1/playlists", headers=publish_auth())
        for p in r.json() if r.is_success else []:
            if p["name"] == "wall4-reel":
                old = [i["content_id"] for i in p["items"]]

        # one playlist per screen so each can be assigned on its own, plus the
        # reel that cycles all of them for the viewer
        by_name = {}
        for name, img in frames:
            path = f"/tmp/wall4-{name}.png"
            img.save(path)
            cid = upload(client, path, name)
            by_name[name] = cid
            print("uploaded", name)

        singles = {
            "wall4-countdown": "countdown-days",
            "wall4-reached": "countdown-reached",
            "wall4-gamecast": "gamecast",
        }
        for playlist, name in singles.items():
            r = client.put(
                f"{SERVER}/api/v1/playlists/{playlist}",
                headers=publish_auth(),
                json={"items": [{"content_id": by_name[name], "duration_ms": 30000}]},
            )
            r.raise_for_status()
            print("playlist", playlist)

        items = [
            {"content_id": by_name[name], "duration_ms": 5000} for name, _ in frames
        ]

        r = client.put(
            f"{SERVER}/api/v1/playlists/wall4-reel",
            headers=publish_auth(),
            json={"items": items},
        )
        r.raise_for_status()
        print("playlist wall4-reel", r.json())

        r = client.put(
            f"{SERVER}/api/v1/assign/device:{DEVICE}",
            headers=publish_auth(),
            json={"playlist": "wall4-reel"},
        )
        r.raise_for_status()
        print("assign", r.json())

        # the viewer shows one screen per device row, so give each design its
        # own stand-in row: the index page then lists all of them at once
        samples = {
            "wall4-countdown": "wall4-countdown",
            "wall4-reached": "wall4-reached",
            "wall4-gamecast": "wall4-gamecast",
        }
        for device, playlist in samples.items():
            register_device(client, device)
            r = client.put(
                f"{SERVER}/api/v1/assign/device:{device}",
                headers=publish_auth(),
                json={"playlist": playlist},
            )
            r.raise_for_status()
            print("assign", device, playlist)

        for cid in old:
            if cid not in [i["content_id"] for i in items]:
                client.delete(
                    f"{SERVER}/api/v1/content/{cid}?force=true", headers=publish_auth()
                )

    print(f"view: {SERVER}/preview/{DEVICE}")
    return 0


def _at(iso: str):
    from datetime import datetime

    return datetime.fromisoformat(iso)


if __name__ == "__main__":
    raise SystemExit(main())

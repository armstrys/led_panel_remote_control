"""Reference publisher for the LED panel server: one-off posts and live services.

A "one-off" is a single image or clip that stays up until something else
replaces it. A "live service" re-renders on a timer and must avoid two failure
modes: putting the same bytes on the wall over and over (new content rows every
tick, which the server never garbage-collects), and clobbering a device that
another publisher is also driving.

`Publisher` handles both: `get_or_create` reuses a content id for bytes it has
already published, and `show` skips the playlist/assign writes when the wall is
already showing exactly what it was asked for.

One-off, from the shell (see `main` at the bottom):

    cd server && uv run python ../tools/publisher.py --image card.png \\
        --playlist scores --device scoreboard-1

Live service, from Python:

    pub = Publisher(SERVER_URL, PUBLISH_TOKEN)
    while True:
        image = render()
        result = pub.show(image, "scores", "scoreboard-1", hold_ms=12000)
        time.sleep(10)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

DEFAULT_HOLD_MS = 10000


def png_bytes(image) -> bytes:
    """Serialize a PIL image (or pass bytes through untouched)."""
    if isinstance(image, (bytes, bytearray)):
        return bytes(image)
    import io

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


@dataclass(frozen=True)
class Result:
    """What `show` did — enough for a service to log or assert on."""

    content_id: str
    uploaded: bool
    changed: bool


class Publisher:
    """Authenticated client that publishes without leaking content rows.

    server: base URL of the LED panel server, e.g. http://localhost:8080
    token:  a PUBLISH_TOKEN (publish scope)
    registry_path: optional JSON file so a restarted service still knows which
        bytes map to which content id. Default: `.publisher-registry.json` next
        to this file's directory, so a service started from any cwd finds its
        ids; pass `registry_path=False` for memory only.
    client: inject an httpx.Client (tests); a default one is created otherwise.
    """

    def __init__(
        self,
        server: str,
        token: str,
        registry_path: str | Path | bool | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.server = server.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.client = client or httpx.Client(timeout=20)
        self._by_hash: dict[str, str] = {}
        if registry_path is None:
            registry_path = Path(__file__).with_name(".publisher-registry.json")
        self.registry = Path(registry_path) if registry_path else None
        if self.registry and self.registry.is_file():
            self._by_hash = json.loads(self.registry.read_text())

    # ---- reads ---------------------------------------------------------

    def device(self, device_id: str) -> dict | None:
        """The device's registered profile (geometry, budget, assignment)."""
        r = self.client.get(f"{self.server}/api/v1/devices", headers=self.headers)
        r.raise_for_status()
        for entry in r.json():
            if entry["id"] == device_id:
                return entry
        return None

    def manifest(self, device_id: str) -> dict:
        """What the board will render next — build the query from its profile."""
        dev = self.device(device_id)
        if dev is None:
            raise LookupError(
                f"device {device_id!r} has never polled; check DEVICE_ID on the board"
            )
        q = (
            f"width={dev['width']}&height={dev['height']}&rotation={dev['rotation']}"
            f"&mirror={int(bool(dev['mirror']))}&max_clip_bytes={dev['max_clip_bytes']}"
        )
        if dev.get("panel_width"):
            q += (
                f"&panel_width={dev['panel_width']}&panel_height={dev['panel_height']}"
                f"&panel_rotations={dev.get('panel_rotations') or ''}"
            )
        r = self.client.get(
            f"{self.server}/api/v1/device/{device_id}/manifest?{q}",
            headers=self.headers,
        )
        r.raise_for_status()
        return r.json()

    def playlists(self) -> dict[str, dict]:
        r = self.client.get(f"{self.server}/api/v1/playlists", headers=self.headers)
        r.raise_for_status()
        return {p["name"]: p for p in r.json()}

    # ---- content -------------------------------------------------------

    def _save_registry(self) -> None:
        if self.registry:
            self.registry.write_text(
                json.dumps(self._by_hash, indent=1, sort_keys=True)
            )

    def get_or_create(self, image, name: str) -> tuple[str, bool]:
        """Content id for these bytes; uploads only when the bytes are new.

        Returns (content_id, uploaded). The registry is keyed by the sha256 of
        the uploaded file, so an unchanged frame costs a dict lookup and one
        GET to confirm the row is still there.
        """
        data = png_bytes(image)
        digest = hashlib.sha256(data).hexdigest()
        if digest in self._by_hash:
            cid = self._by_hash[digest]
            probe = self.client.get(
                f"{self.server}/api/v1/content/{cid}", headers=self.headers
            )
            if probe.status_code == 200:
                return cid, False
            self._by_hash.pop(digest, None)
        r = self.client.post(
            f"{self.server}/api/v1/content",
            headers=self.headers,
            files={"file": ("frame.png", data, "image/png")},
            data={"name": name},
        )
        r.raise_for_status()
        cid = r.json()["id"]
        self._by_hash[digest] = cid
        self._save_registry()
        return cid, True

    # ---- writing -------------------------------------------------------

    def show(
        self,
        image,
        playlist: str,
        device: str,
        hold_ms: int = DEFAULT_HOLD_MS,
        name: str = "",
    ) -> Result:
        """Put this image on the wall: upload if new, set playlist, assign.

        Idempotent: if the playlist already holds exactly this content with this
        hold and the device is already assigned to it, nothing is written and
        `changed` is False. That is what makes a service loop safe — a quiet
        tick is three GETs and no upload.
        """
        cid, uploaded = self.get_or_create(image, name or playlist)
        want = [{"content_id": cid, "duration_ms": hold_ms}]
        playlists = self.playlists()
        current = playlists.get(playlist)
        dev = self.device(device)
        assigned = bool(dev and dev.get("assignment") == playlist)

        if current and current["items"] == want and assigned:
            return Result(cid, uploaded, False)

        stale = [i["content_id"] for i in (current or {}).get("items", [])]
        if not current or current["items"] != want:
            r = self.client.put(
                f"{self.server}/api/v1/playlists/{playlist}",
                headers=self.headers,
                json={"items": want},
            )
            r.raise_for_status()

        if not assigned:
            r = self.client.put(
                f"{self.server}/api/v1/assign/device:{device}",
                headers=self.headers,
                json={"playlist": playlist},
            )
            r.raise_for_status()

        dead = self._delete_unused(stale, keep=cid)
        if dead:  # keep the registry the size of the live content set
            self._by_hash = {h: c for h, c in self._by_hash.items() if c not in dead}
            self._save_registry()
        return Result(cid, uploaded, True)

    def _delete_unused(self, candidates: list[str], keep: str) -> set[str]:
        """Delete content only when no playlist references it any more.

        The server never expires content rows (only rendered blobs and device
        records), so a publisher that re-uploads every tick leaks a row and a
        source PNG per tick. Attempting this delete, and tolerating a 409, is
        the difference between a service and a slow 413.
        """
        dead: set[str] = set()
        if not candidates:
            return dead
        referenced = {
            item["content_id"]
            for p in self.playlists().values()
            for item in p.get("items", [])
        }
        for cid in set(candidates):
            if cid == keep or cid in referenced:
                continue
            r = self.client.delete(
                f"{self.server}/api/v1/content/{cid}", headers=self.headers
            )
            if r.status_code < 300:
                dead.add(cid)
        return dead


def _read_image(path: str) -> bytes:
    # PNG, GIF, zip: the server decodes all of them.
    return Path(path).read_bytes()


def main() -> int:
    ap = argparse.ArgumentParser(description="Publish one image to a device, once.")
    ap.add_argument(
        "--server", default=os.getenv("SERVER_URL", "http://localhost:8080")
    )
    ap.add_argument("--token", default=os.getenv("PUBLISH_TOKEN", ""))
    ap.add_argument("--image", required=True, help="PNG/GIF file to show")
    ap.add_argument("--playlist", required=True, help="playlist name to (re)create")
    ap.add_argument("--device", required=True, help="device id from /api/v1/devices")
    ap.add_argument("--hold-ms", type=int, default=DEFAULT_HOLD_MS)
    a = ap.parse_args()

    pub = Publisher(a.server, a.token)
    result = pub.show(_read_image(a.image), a.playlist, a.device, a.hold_ms, a.playlist)
    print(
        f"{a.playlist} -> {a.device}: content {result.content_id} "
        f"({'uploaded' if result.uploaded else 'reused'}, "
        f"{'changed' if result.changed else 'no change'})"
    )
    manifest = pub.manifest(a.device)
    clip = manifest.get("clip")
    print(
        f"board will show: {clip['frame_count'] if clip else 0} frame(s), "
        f"{clip['duration_ms'] if clip else 0} ms, truncated={manifest.get('truncated')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Download what a device is actually being served and render it as a viewer sees it.

    uv run python preview.py --device probe --out /tmp/wall.png

Undoes the server's per-panel 180 flips (so an upside-down mounted panel reads
right way up) and expands the RGB332 indices through the client's palette.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from app.render import Profile, unorient_panels  # noqa: E402

SERVER = os.environ.get("LED_SERVER") or os.environ.get("SERVER_URL", "http://127.0.0.1:8090")
TOKEN = os.environ.get("LED_PUBLISH_TOKEN") or os.environ.get("PUBLISH_TOKEN", "")


def palette() -> list[tuple[int, int, int]]:
    out = []
    for i in range(256):
        r, g, b = (i >> 5) & 7, (i >> 2) & 7, i & 3
        out.append((round(r * 255 / 7), round(g * 255 / 7), round(b * 255 / 3)))
    return out


def unpack(data: bytes):
    magic, _ver, _pf, w, h, n = struct.unpack_from("<2sBBBBH", data, 0)
    assert magic == b"ZC"
    durs = list(struct.unpack_from(f"<{n}I", data, 8))
    off = 8 + 4 * n
    frames = [data[off + i * w * h : off + (i + 1) * w * h] for i in range(n)]
    return w, h, durs, frames


def viewer_view(idx: np.ndarray, w: int, h: int, panel: tuple[int, int], rotations: list[int]):
    if not rotations:
        return idx
    profile = Profile(
        width=w, height=h, panel_width=panel[0], panel_height=panel[1],
        panel_rotations=tuple(rotations),
    )
    return unorient_panels(idx, profile)


def fetch_frame(device: str, w: int, h: int, panel_width: int, panel_height: int, rotations: str, budget: int):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    q = (
        f"width={w}&height={h}&rotation=0&mirror=0&max_clip_bytes={budget}"
        f"&panel_width={panel_width}&panel_height={panel_height}&panel_rotations={rotations}"
    )
    m = httpx.get(f"{SERVER}/api/v1/device/{device}/manifest?{q}", headers=headers, timeout=20).json()
    clip = m["clip"]
    data = httpx.get(f"{SERVER}{clip['url']}", headers=headers, timeout=30).content
    return m, unpack(data)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="probe")
    ap.add_argument("--width", type=int, default=64)
    ap.add_argument("--height", type=int, default=64)
    ap.add_argument("--panel-width", type=int, default=64)
    ap.add_argument("--panel-height", type=int, default=32)
    ap.add_argument("--rotations", default="180,0")
    ap.add_argument("--budget", type=int, default=131072)
    ap.add_argument("--out", default="/tmp/wall.png")
    a = ap.parse_args()

    m, (w, h, durs, frames) = fetch_frame(
        a.device, a.width, a.height, a.panel_width, a.panel_height, a.rotations, a.budget
    )
    rot = [int(v) for v in a.rotations.split(",") if v]
    pal = np.array(palette(), dtype=np.uint8)
    idx = np.frombuffer(frames[0], dtype=np.uint8).reshape(h, w)
    idx = viewer_view(idx, w, h, (a.panel_width, a.panel_height), rot)
    Image.fromarray(pal[idx]).save(a.out)
    print(
        f"{a.device}: {len(frames)} frame(s), {sum(durs)} ms, {m.get('brightness')} bright, "
        f"truncated={m.get('truncated')} -> {a.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Simulate the brightness fade (wake-up sequence) as a short GIF.

    cd server
    uv run python ../tools/wake_preview.py --server http://...:8090 --token ... \
        --playlist demo-hello --fade-ms 30000 --out ../previews/wake.gif

The client fades by scaling the palette (rgbmatrix's own brightness is on/off),
so the wall's appearance over a fade is exactly the rendered frame multiplied by
the level. This takes frame 0 of a playlist, scales it through the same levels
the client uses (32 steps, linear over `fade_ms`), and writes a GIF that plays
the whole fade in `--gif-ms` (default 2000 ms) so you can watch it quickly.
"""

import argparse
import os
import sys
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from app import zclip  # noqa: E402
from app.render import rgb332_palette  # noqa: E402

STEPS = 32  # must match BRIGHTNESS_STEPS in client/code.py


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default=os.getenv("SERVER_URL", "http://localhost:8080"))
    parser.add_argument("--token", default=os.getenv("PUBLISH_TOKEN", ""))
    parser.add_argument("--playlist", default="demo-hello")
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--height", type=int, default=64)
    parser.add_argument("--panel", default="64x32")
    parser.add_argument("--rotations", default="")
    parser.add_argument("--fade-ms", type=int, default=30000)
    parser.add_argument("--gif-ms", type=int, default=2000)
    parser.add_argument("--out", default="previews/wake.gif")
    args = parser.parse_args()

    headers = {"Authorization": "Bearer " + args.token}
    pw, ph = (int(v) for v in args.panel.split("x"))
    rotations = [int(v) for v in args.rotations.split(",") if v]
    query = (
        f"width={args.width}&height={args.height}&rotation=0&mirror=0&max_clip_bytes=131072"
    )
    if rotations:
        query += (
            f"&panel_width={pw}&panel_height={ph}"
            f"&panel_rotations={','.join(str(r) for r in rotations)}"
        )

    device = "preview-wake"
    httpx.put(
        args.server + f"/api/v1/assign/device:{device}",
        headers=headers,
        json={"playlist": args.playlist},
    ).raise_for_status()
    manifest = httpx.get(
        args.server + f"/api/v1/device/{device}/manifest?{query}", headers=headers
    ).json()
    clip = manifest["clip"]
    if clip is None:
        raise SystemExit(f"playlist {args.playlist} has no frames")
    data = httpx.get(args.server + clip["url"], headers=headers).content
    parsed = zclip.unpack(data)
    w, h = parsed["width"], parsed["height"]
    indices = np.frombuffer(parsed["frames"][0], dtype=np.uint8).reshape(h, w).copy()
    if rotations:
        index = 0
        for row in range(h // ph):
            for col in range(w // pw):
                if rotations[index] == 180:
                    ys, xs = slice(row * ph, (row + 1) * ph), slice(col * pw, (col + 1) * pw)
                    indices[ys, xs] = np.rot90(indices[ys, xs], 2)
                index += 1

    palette = np.array(rgb332_palette(), dtype=np.float32)
    base = palette[indices]  # what the panel shows at brightness 1.0

    frames = []
    for step in range(STEPS + 1):
        level = step / STEPS
        frames.append(Image.fromarray((base * level).astype(np.uint8)))
    per_frame = max(20, round(args.gif_ms / (STEPS + 1)))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        out, save_all=True, append_images=frames[1:], duration=per_frame, loop=0
    )
    print(
        f"{out}: {STEPS + 1} steps from black to full, {per_frame} ms/frame "
        f"({sum([per_frame] * (STEPS + 1))} ms total; the wall takes {args.fade_ms} ms)"
    )
    print(f"brightness per step: {1 / STEPS:.3f} (matches the client's BRIGHTNESS_STEPS={STEPS})")


if __name__ == "__main__":
    main()

"""Write PNG/GIF previews of what the wall will show, straight from the server.

    cd server
    uv run python ../tools/preview.py --server http://...:8090 --token ... \
        --width 64 --height 64 --panel 64x32 --rotations 180,0 --out previews

For every playlist named `<prefix>-<name>` (and `<prefix>` itself, written as
`<prefix>.gif`) this assigns the playlist to a throwaway device id, asks the
server for that device's rendered `.zclip`, and expands it with the RGB332
palette the client uses — so the preview shows the real quantized, dithered,
per-panel-flipped result, not the authored source. Panel flips are undone so
you see the wall the way a viewer does.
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


def viewer_view(indices, w, h, panel, rotations):
    """Undo per-panel 180 flips: the framebuffer as a viewer sees the wall."""
    if not rotations:
        return indices
    pw, ph = panel
    out = indices.copy()
    index = 0
    for row in range(h // ph):
        for col in range(w // pw):
            if rotations[index] == 180:
                ys = slice(row * ph, (row + 1) * ph)
                xs = slice(col * pw, (col + 1) * pw)
                out[ys, xs] = np.rot90(indices[ys, xs], 2)
            index += 1
    return out


def write_preview(path, frames, durations):
    """P-mode frames share the RGB332 palette exactly, so GIF export is lossless."""
    palette = [c for rgb in rgb332_palette() for c in rgb]
    images = []
    for frame in frames:
        img = Image.frombytes("P", (frame.shape[1], frame.shape[0]), frame.tobytes())
        img.putpalette(palette)
        images.append(img)
    if len(images) == 1:
        images[0].convert("RGB").save(path.with_suffix(".png"))
        return path.with_suffix(".png")
    images[0].save(
        path.with_suffix(".gif"),
        save_all=True,
        append_images=images[1:],
        duration=durations,
        loop=0,
    )
    return path.with_suffix(".gif")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default=os.getenv("SERVER_URL", "http://localhost:8080"))
    parser.add_argument("--token", default=os.getenv("PUBLISH_TOKEN", ""))
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--height", type=int, default=64)
    parser.add_argument("--panel", default="64x32")
    parser.add_argument("--rotations", default="")
    parser.add_argument("--prefix", default="demo")
    parser.add_argument("--out", default="previews")
    parser.add_argument("--max-clip-bytes", type=int, default=131072)
    args = parser.parse_args()

    headers = {"Authorization": "Bearer " + args.token}
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    pw, ph = (int(v) for v in args.panel.split("x"))
    rotations = [int(v) for v in args.rotations.split(",") if v]

    query = (
        f"width={args.width}&height={args.height}&rotation=0&mirror=0"
        f"&max_clip_bytes={args.max_clip_bytes}"
    )
    if rotations:
        query += (
            f"&panel_width={pw}&panel_height={ph}"
            f"&panel_rotations={','.join(str(r) for r in rotations)}"
        )

    playlists = httpx.get(args.server + "/api/v1/playlists", headers=headers).json()
    names = [p["name"] for p in playlists if p["name"] == args.prefix or p["name"].startswith(args.prefix + "-")]
    if not names:
        raise SystemExit(f"no playlists matching {args.prefix}*")

    for name in sorted(names, key=lambda n: (n != args.prefix, n)):
        device = "preview"  # one throwaway id, keeps the real device untouched
        httpx.put(
            args.server + f"/api/v1/assign/device:{device}",
            headers=headers,
            json={"playlist": name},
        ).raise_for_status()
        manifest = httpx.get(
            args.server + f"/api/v1/device/{device}/manifest?{query}", headers=headers
        ).json()
        clip = manifest["clip"]
        if clip is None:
            print(f"  {name}: no clip (empty playlist?)")
            continue
        if manifest.get("truncated"):
            print(f"  ! {name}: server truncated this clip to fit the frame budget")
        data = httpx.get(args.server + clip["url"], headers=headers).content
        parsed = zclip.unpack(data)
        frames = [
            viewer_view(
                np.frombuffer(f, dtype=np.uint8).reshape(parsed["height"], parsed["width"]),
                parsed["width"],
                parsed["height"],
                (pw, ph),
                rotations,
            )
            for f in parsed["frames"]
        ]
        label = args.prefix if name == args.prefix else name[len(args.prefix) + 1 :]
        path = write_preview(out_dir / label, frames, parsed["durations"])
        print(
            f"  {name:16s} {parsed['frame_count']:2d} frames "
            f"{sum(parsed['durations']):5d} ms -> {path}"
        )


if __name__ == "__main__":
    main()

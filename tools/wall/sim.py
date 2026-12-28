"""Simulate what the wall will actually show: quantize like the server does,
undo the per-panel 180 flips, and print ASCII + save an upscaled PNG.

    uv run python sim.py countdown --geometry 64x128 --ascii \
        --target 2030-06-01T12:00:00+00:00 --label LAUNCH
    uv run python sim.py nflgamecast --geometry 64x128

This is a look-check for layout, not a verification of what the board is being
served (compare content hashes for that).
"""

from __future__ import annotations

import argparse
import importlib
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from countdown import parse_target
from PIL import Image

# the server package, two levels up from tools/wall
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from app.render import Profile, render_frame, unorient_panels

CHARS = " .:-=+*#%@"

# Geometry presets: (width, height, panel_rotations in chain order). Do not
# guess the rotations for a new wall — copy what the board's manifest reports.
GEOMETRIES = {
    "64x64": (64, 64, (180, 0)),
    "64x128": (64, 128, (180, 0, 0, 0)),
    "128x64": (128, 64, (0, 0, 0, 0)),
}


def palette() -> np.ndarray:
    out = np.zeros((256, 3), dtype=np.uint8)
    for i in range(256):
        out[i] = (
            ((i >> 5) & 7) * 255 // 7,
            ((i >> 2) & 7) * 255 // 7,
            (i & 3) * 255 // 3,
        )
    return out


def quantized(
    module,
    now: datetime | None,
    profile: Profile,
    screen: str | None = None,
    target: datetime | None = None,
    label: str = "",
) -> np.ndarray:
    if screen:
        fn = getattr(module, f"render_{screen}")
        if screen == "countdown":
            img = fn(now, target, label)
        elif screen == "reached":
            img = fn(label)
        else:
            img = fn()
    elif module.__name__ in ("countdown", "countdown_tall", "wall4"):
        img = module.render(now, target, label)
    else:
        img = module.render(now)
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    frame = render_frame(arr, profile)
    idx = np.frombuffer(frame, dtype=np.uint8).reshape(
        profile.height, profile.width
    )
    idx = unorient_panels(idx, profile)
    return palette()[idx]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("module")
    ap.add_argument("--geometry", default="64x64", choices=sorted(GEOMETRIES))
    ap.add_argument(
        "--rotations",
        default=None,
        help="comma list overriding the geometry's panel_rotations, in chain order "
        "(copy it from what the board's manifest poll reports)",
    )
    ap.add_argument("--at", default=None, help="ISO local time, default now")
    ap.add_argument("--target", default=None, help="ISO8601 target for countdown renderers")
    ap.add_argument("--label", default="", help="event label for countdown renderers")
    ap.add_argument("--tz", default=None, help="IANA timezone for a naive --target")
    ap.add_argument("--out", default="/tmp/sim.png")
    ap.add_argument("--ascii", action="store_true")
    ap.add_argument(
        "--screen",
        default=None,
        help="renderer to call instead of render(now): wall4.py has "
        "countdown, reached and gamecast (see render_<name>)",
    )
    a = ap.parse_args()

    module = importlib.import_module(a.module)
    now = datetime.fromisoformat(a.at) if a.at else None
    target = parse_target(a.target, a.tz) if a.target else None
    width, height, rotations = GEOMETRIES[a.geometry]
    if a.rotations:
        rotations = tuple(int(v) for v in a.rotations.split(","))
    profile = Profile(
        width=width,
        height=height,
        rotation=0,
        mirror=False,
        panel_width=64,
        panel_height=32,
        panel_rotations=rotations,
    )
    rgb = quantized(module, now, profile, a.screen, target, a.label)
    scale = max(1, 512 // width)
    Image.fromarray(rgb).resize((width * scale, height * scale), Image.NEAREST).save(
        a.out
    )
    print("wrote", a.out)
    if a.ascii:
        lum = rgb.mean(axis=2)
        for y in range(rgb.shape[0]):
            print("".join(CHARS[min(9, int(v / 256 * 10))] for v in lum[y]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

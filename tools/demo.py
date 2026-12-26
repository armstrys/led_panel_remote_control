"""Generate a set of demo assets and publish them as playlists.

    cd server
    SERVER_URL=http://<host>:8080 PUBLISH_TOKEN=... \
        uv run python ../tools/demo.py --device probe [--width 64] [--height 64]

Uploads each asset as content, makes a one-item playlist `demo-<name>` for each,
and one `demo` playlist that cycles through all of them. Assign `demo` to a
device, or any single `demo-<name>`.

Assets: hello, bars, checker, ramp (static) and count, bounce, rainbow, spinner,
pulse, sun, marquee (animated). `--only sun` publishes just that one. Frame counts stay inside the device's clip budget for
64x64 (31 frames) and 64x32 (63 frames).
"""

import argparse
import colorsys
import io
import math
import os
import sys
import zipfile
from pathlib import Path

import httpx
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from testcard import font, stamp  # noqa: E402

STATIC_HOLD_MS = 3000


def blank(w, h):
    return Image.new("RGB", (w, h), (0, 0, 0))


def text_image(w, h, text, size=None, sub=None):
    img = blank(w, h)
    size = size or max(8, int(h * 0.42))
    bbox = font(size).getbbox(text)
    stamp(img, text, (w - (bbox[2] - bbox[0])) // 2, (h - (bbox[3] - bbox[1])) // 2 - (4 if sub else 0), size)
    if sub:
        small = max(8, int(h * 0.25))
        bbox = font(small).getbbox(sub)
        stamp(img, sub, (w - (bbox[2] - bbox[0])) // 2, h - (bbox[3] - bbox[1]) - 2, small)
    return img


# ---- static assets ----


def hello(w, h, budget):
    return [text_image(w, h, "Hello", sub=f"{w}x{h}")]


def bars(w, h, budget):
    img = blank(w, h)
    draw = ImageDraw.Draw(img)
    colors = [
        (255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
        (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0),
    ]
    for i, color in enumerate(colors):
        x0 = i * w // len(colors)
        x1 = (i + 1) * w // len(colors)
        draw.rectangle([x0, 0, x1 - 1, h - 1], fill=color)
    return [img]


def checker(w, h, budget):
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    ys, xs = np.mgrid[0:h, 0:w]
    arr[(xs + ys) % 2 == 0] = 255              # 1px checkerboard: sharpness test
    for i, level in enumerate((64, 128, 192)):  # grey bands: see the dither pattern
        y0 = h // 2 + i * (h - h // 2) // 3
        y1 = h // 2 + (i + 1) * (h - h // 2) // 3
        arr[y0:y1, :] = level
    return [Image.fromarray(arr)]


def ramp(w, h, budget):
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    xs = np.linspace(0, 255, w).astype(np.uint8)
    arr[: h // 2, :, :] = xs[None, :, None]            # grey ramp
    hues = np.linspace(0, 1, w, endpoint=False)
    colors = np.array([colorsys.hsv_to_rgb(t, 1, 1) for t in hues]) * 255
    arr[h // 2 :, :, :] = colors.astype(np.uint8)[None, :, :]   # hue ramp
    return [Image.fromarray(arr)]


# ---- animated assets ----


def count(w, h, budget, per_frame=300):
    frames = []
    for digit in range(10):
        img = blank(w, h)
        label = str(digit)
        size = max(8, int(h * 0.8))
        bbox = font(size).getbbox(label)
        stamp(img, label, (w - (bbox[2] - bbox[0])) // 2, (h - (bbox[3] - bbox[1])) // 2, size)
        frames.append(img)
    return frames, per_frame


def bounce(w, h, budget, n=16, per_frame=60):
    frames = []
    r = max(2, min(w, h) // 10)
    for i in range(n):
        img = blank(w, h)
        t = i / n * 2 * math.pi
        x = (w - 1 - 2 * r) * (0.5 + 0.5 * math.sin(t)) + r
        y = (h - 1 - 2 * r) * (0.5 + 0.5 * math.sin(2 * t)) + r
        ImageDraw.Draw(img).ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255))
        frames.append(img)
    return frames, per_frame


def rainbow(w, h, budget, n=12, per_frame=70):
    frames = []
    for i in range(n):
        color = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(i / n, 1, 1))
        frames.append(Image.new("RGB", (w, h), color))
    return frames, per_frame


def spinner(w, h, budget, n=8, per_frame=80):
    frames = []
    cx, cy = w / 2, h / 2
    reach = min(w, h) / 2 - 1
    for i in range(n):
        img = blank(w, h)
        angle = 2 * math.pi * i / n
        x, y = cx + reach * math.cos(angle), cy + reach * math.sin(angle)
        ImageDraw.Draw(img).line([cx, cy, x, y], fill=(255, 255, 255), width=2)
        frames.append(img)
    return frames, per_frame


def pulse(w, h, budget, n=10, per_frame=90):
    frames = []
    box = (w // 4, h // 4, 3 * w // 4, 3 * h // 4)
    for i in range(n):
        level = int(255 * (0.5 - 0.5 * math.cos(2 * math.pi * i / n)))
        img = blank(w, h)
        ImageDraw.Draw(img).rectangle(box, fill=(level, level, level))
        frames.append(img)
    return frames, per_frame


def sun(w, h, budget, per_frame=140):
    """An orange sun that progressively brightens and heats up.

    The ramp starts at ~0.33 of full scale, not 0: after the server's gamma 2.6
    and RGB332 quantization anything below that rounds to black, so a ramp from
    0 would sit dark for the first third of the clip.
    """
    n = min(24, budget)
    ys, xs = np.mgrid[0:h, 0:w]
    cx, cy = (w - 1) / 2, (h - 1) / 2
    radius = min(w, h) * 0.30
    dist = np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2)
    disc = np.clip((radius - dist) / (radius * 0.35), 0.0, 1.0)
    disc = disc * disc * (3 - 2 * disc)                      # rounder limb
    halo = np.clip(1.0 - dist / (radius * 1.9), 0.0, 1.0) ** 3 * 0.35
    shape = np.clip(disc + halo, 0.0, 1.0)
    frames = []
    for i in range(n):
        t = i / (n - 1)
        # linear in the encoded value: after gamma 2.6 the perceived steps come
        # out even (measured 1.4x min/max step; an ease-in gave 4.6x)
        level = 0.33 + 0.67 * t
        color = np.array([255.0, 130.0 + 90.0 * level, 25.0 + 90.0 * level]) * level
        arr = np.clip(shape[..., None] * color[None, None, :], 0, 255).astype(np.uint8)
        frames.append(Image.fromarray(arr))
    return frames, per_frame


def marquee(w, h, budget, per_frame=70):
    size = max(8, int(h * 0.34))
    text = "Hello from the wall!   "
    f = font(size)
    left, top, right, bottom = f.getbbox(text)
    strip = Image.new("RGB", (right - left + 4, bottom - top + 4), (0, 0, 0))
    ImageDraw.Draw(strip).text((2 - left, 2 - top), text, font=f, fill=(255, 255, 255))
    strip = strip.point(lambda v: 255 if v > 96 else 0)
    canvas = Image.new("RGB", (w + strip.width, h), (0, 0, 0))
    canvas.paste(strip, (0, (h - strip.height) // 2))
    span = canvas.width - w
    # Pick the step so the whole scroll fits the frame budget instead of clipping.
    step = max(1, math.ceil(span / max(1, budget - 1)))
    frames = []
    x = 0
    while x <= span and len(frames) < budget:
        frames.append(canvas.crop((x, 0, x + w, h)))
        x += step
    return frames, per_frame


ASSETS = {
    "hello": hello,
    "bars": bars,
    "checker": checker,
    "ramp": ramp,
    "count": count,
    "bounce": bounce,
    "rainbow": rainbow,
    "spinner": spinner,
    "pulse": pulse,
    "sun": sun,
    "marquee": marquee,
}


def frame_budget(w, h, max_clip_bytes=131072):
    return (max_clip_bytes - 8) // (4 + w * h)


def encode(frames):
    """One frame -> PNG; many -> a zip of zero-padded PNGs (server ingest rule)."""
    if len(frames) == 1:
        buf = io.BytesIO()
        frames[0].save(buf, format="PNG")
        return buf.getvalue(), "png"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, frame in enumerate(frames):
            png = io.BytesIO()
            frame.save(png, format="PNG")
            zf.writestr(f"frame_{i:02d}.png", png.getvalue())
    return buf.getvalue(), "zip"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default=os.getenv("SERVER_URL", "http://localhost:8080"))
    parser.add_argument("--token", default=os.getenv("PUBLISH_TOKEN", ""))
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--height", type=int, default=64)
    parser.add_argument("--device", default="", help="assign to device:{id} (or 'default')")
    parser.add_argument("--only", default="", help="comma separated asset names")
    args = parser.parse_args()

    headers = {"Authorization": "Bearer " + args.token}
    budget = frame_budget(args.width, args.height)
    wanted = [n.strip() for n in args.only.split(",") if n.strip()] or list(ASSETS)

    combined = []
    used = 0
    skipped = []
    for name in wanted:
        result = ASSETS[name](args.width, args.height, budget)
        frames, per_frame = result if isinstance(result, tuple) else (result, None)
        if len(frames) > budget:
            print(f"  ! {name}: {len(frames)} frames exceeds budget {budget}, trimming")
            frames = frames[:budget]
        data, kind = encode(frames)
        r = httpx.post(
            args.server + "/api/v1/content",
            headers=headers,
            files={"file": (f"{name}.{kind}", data)},
            data={"name": name},
        )
        r.raise_for_status()
        content_id = r.json()["id"]
        hold = len(frames) * per_frame if per_frame else STATIC_HOLD_MS
        httpx.put(
            args.server + f"/api/v1/playlists/demo-{name}",
            headers=headers,
            json={"items": [{"content_id": content_id, "duration_ms": hold}]},
        ).raise_for_status()
        if used + len(frames) <= budget:
            combined.append({"content_id": content_id, "duration_ms": hold})
            used += len(frames)
        else:
            skipped.append(name)
        print(f"  {name:8s} {len(frames):2d} frames  {hold:5d} ms  -> playlist demo-{name}")

    if combined and not args.only:  # --only must not shrink the combined playlist
        httpx.put(
            args.server + "/api/v1/playlists/demo", headers=headers, json={"items": combined}
        ).raise_for_status()
    note = f"; not in demo (frame budget {budget}): {', '.join(skipped)}" if skipped else ""
    print(f"playlist demo: {len(combined)} items, {used}/{budget} frames{note}")
    if args.device:
        target = "default" if args.device == "default" else f"device:{args.device}"
        httpx.put(
            args.server + f"/api/v1/assign/{target}",
            headers=headers,
            json={"playlist": "demo"},
        ).raise_for_status()
        print(f"assigned demo -> {target}")


if __name__ == "__main__":
    main()

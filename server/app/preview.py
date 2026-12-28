"""What a device should be showing — the same clip the board is served, as a
picture and as a small JSON payload.

The board's screen is RGB332 indices the server already dithered and per-panel
flipped. This re-expands that clip through the client's palette and undoes the
panel flips, so it is what a viewer's eye would see — and it is built from the
same `manifest.build` call the device makes, so a preview cannot drift from the
glass while the wall is switched off.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime

import numpy as np
from PIL import Image

from . import manifest, render, zclip

# The board polls every POLL_INTERVAL_MS (2 s). A device that has not polled in
# a minute is treated as off — the case this preview exists to serve.
ONLINE_WINDOW_S = 60.0


def online_window_s(poll_interval_ms: int) -> float:
    """How long a device may stay quiet before the preview calls it off. A wall
    moved to a slow poll interval is not offline just because it polls rarely."""
    return max(ONLINE_WINDOW_S, 2 * poll_interval_ms / 1000.0)


def is_online(last_seen: str | None, poll_interval_ms: int) -> bool:
    age = age_seconds(last_seen)
    return age is not None and age <= online_window_s(poll_interval_ms)


def age_seconds(last_seen: str | None) -> float | None:
    if not last_seen:
        return None
    try:
        then = datetime.fromisoformat(last_seen)
    except ValueError:
        return None
    return max(0.0, (datetime.now(UTC) - then).total_seconds())


def profile_for(device: dict) -> render.Profile:
    """The registered geometry of a device row, as a render profile."""
    rotations = device.get("panel_rotations") or ""
    return render.Profile(
        width=device["width"],
        height=device["height"],
        rotation=device["rotation"],
        mirror=bool(device["mirror"]),
        panel_width=device.get("panel_width") or 0,
        panel_height=device.get("panel_height") or 0,
        panel_rotations=tuple(int(v) for v in rotations.split(",") if v != ""),
    )


def geometry_line(device: dict) -> str:
    bits = [f"{device['width']}x{device['height']}"]
    if device.get("panel_width") and device.get("panel_height"):
        profile = profile_for(device)
        layout = render.panel_layout(profile)
        rots = device.get("panel_rotations") or ""
        bits.append(
            f"{layout['across_v']}x{layout['down_v']} of "
            f"{layout['mounted_w']}x{layout['mounted_h']}"
            + (f", panel rotations {rots}" if rots else "")
        )
        if layout["odd"]:
            bits.append(f"viewer wall {layout['viewer_w']}x{layout['viewer_h']}")
    if device.get("rotation"):
        bits.append(f"rotation {device['rotation']}")
    if device.get("mirror"):
        bits.append("mirrored")
    return "; ".join(bits)


def served(
    store, settings, device: dict
) -> tuple[list[np.ndarray], list[int], dict | None]:
    """(index frames, durations, clip block) for what this device is served.

    Frames are panel-flip-undone, i.e. the viewer's view of the physical wall.
    """
    profile = profile_for(device)
    body = manifest.build(
        store, settings, device["id"], profile, device["max_clip_bytes"]
    )
    clip = body.get("clip")
    if not clip:
        return [], [], None
    data = store.read_blob(clip["hash"])
    if data is None:
        return [], [], clip
    meta = zclip.unpack(data)
    frames = [
        np.ascontiguousarray(
            render.unorient_panels(
                np.frombuffer(raw, dtype=np.uint8).reshape(
                    meta["height"], meta["width"]
                ),
                profile,
            )
        )
        for raw in meta["frames"]
    ]
    return frames, meta["durations"], clip


def payload(store, settings, device: dict) -> dict:
    """What the wall should show, in one dict (no pixels)."""
    age = age_seconds(device.get("last_seen"))
    playlist, brightness, fade_ms, poll_interval_ms = manifest.resolve(
        store, settings, device["id"]
    )
    body = manifest.build(
        store, settings, device["id"], profile_for(device), device["max_clip_bytes"]
    )
    return {
        "device": {
            "id": device["id"],
            "width": device["width"],
            "height": device["height"],
            "rotation": device["rotation"],
            "mirror": bool(device["mirror"]),
            "panel_width": device.get("panel_width"),
            "panel_height": device.get("panel_height"),
            "panel_rotations": device.get("panel_rotations"),
        },
        "playlist": playlist,
        "brightness": brightness,
        "fade_ms": fade_ms,
        "poll_interval_ms": poll_interval_ms,
        "online": is_online(device.get("last_seen"), poll_interval_ms),
        "age_s": age,
        "geometry": geometry_line(device),
        "truncated": body.get("truncated", False),
        "missing": body.get("missing", 0),
        "clip": body.get("clip"),
        # the page watches this to know when to reload the picture
        "version": body["version"],
    }


def _paletted(indices: np.ndarray) -> Image.Image:
    """A P-mode image whose 256-entry palette is exactly the client's RGB332."""
    image = Image.fromarray(indices, mode="P")
    image.putpalette(
        np.array(render.rgb332_palette(), dtype=np.uint8).reshape(-1).tolist()
    )
    return image


def png(store, settings, device: dict, index: int = 0) -> tuple[bytes, dict]:
    """PNG of one frame plus the clip block (frame_count, duration_ms, ...)."""
    frames, _durations, clip = served(store, settings, device)
    if not frames or clip is None:
        raise LookupError("no clip is assigned to this device")
    frame = frames[max(0, min(len(frames) - 1, index))]
    buf = io.BytesIO()
    _paletted(frame).save(buf, format="PNG")
    return buf.getvalue(), clip


def gif(store, settings, device: dict) -> tuple[bytes, dict]:
    """Animated GIF of the whole clip (one frame for a still) plus the clip block."""
    frames, durations, clip = served(store, settings, device)
    if not frames or clip is None:
        raise LookupError("no clip is assigned to this device")
    images = [_paletted(f) for f in frames]
    buf = io.BytesIO()
    if len(images) == 1:
        images[0].save(buf, format="GIF")
    else:
        # durations come from the same clip the board plays, so the preview
        # animates at the wall's pace
        images[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=images[1:],
            duration=durations,
            loop=0,
            disposal=2,
            optimize=False,
        )
    return buf.getvalue(), clip

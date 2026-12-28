"""Assignment resolution, playlist flattening, variant caching, manifest ETag."""

import hashlib
import json

from . import render, zclip
from .config import Settings
from .store import Store


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_clip(
    store: Store,
    playlist: str,
    profile: render.Profile,
    max_clip_bytes: int,
) -> tuple[dict | None, bool, int]:
    """Flatten a playlist into one cached .zclip for this device profile."""
    items = store.get_playlist(playlist)
    if not items:
        return None, False, 0

    resolved = []
    missing = 0
    for item in items:
        content = store.get_content(item["content_id"])
        if content:
            resolved.append((content, item.get("duration_ms")))
        else:  # deleted sources are skipped, per spec §5, but flagged
            missing += 1
    if not resolved:
        return None, False, missing

    fingerprint = _sha(
        json.dumps(
            [[c["id"], c["source_hash"], d] for c, d in resolved], sort_keys=True
        ).encode()
    )
    key = _sha(
        f"{fingerprint}|{profile}|{zclip.PIXEL_FORMAT_RGB332}|{max_clip_bytes}".encode()
    )
    cached = store.get_variant(key)
    if cached:
        blob_hash, meta = cached
    else:
        budget = zclip.frames_fitting(max_clip_bytes, profile.width, profile.height)
        available = sum(c["frame_count"] for c, _ in resolved)
        frames: list[bytes] = []
        durations: list[int] = []
        for content, total_ms in resolved:
            if len(frames) >= budget:
                break
            effective = zclip.scale_durations(content["base_durations"], total_ms)
            for rgb, duration in zip(
                store.read_frames(content["id"], content["frame_count"]), effective
            ):
                if len(frames) >= budget:
                    break
                frames.append(render.render_frame(rgb, profile))
                durations.append(duration)
        if not frames:
            return None, True, missing
        truncated = len(frames) < available
        data = zclip.pack(frames, durations, profile.width, profile.height)
        blob_hash = _sha(data)
        store.write_blob(blob_hash, data)
        meta = {
            "frame_count": len(frames),
            "duration_ms": sum(durations),
            "truncated": truncated,
        }
        store.put_variant(key, blob_hash, meta)

    clip = {
        "hash": blob_hash,
        "url": f"/api/v1/assets/{blob_hash}.zclip",
        "frame_count": meta["frame_count"],
        "duration_ms": meta["duration_ms"],
    }
    return clip, bool(meta["truncated"]), missing


def resolve(
    store: Store, settings: Settings, device_id: str
) -> tuple[str | None, float, int, int]:
    device_override = store.get_assignment(f"device:{device_id}") or {}
    default = store.get_assignment("default") or {}
    playlist = device_override.get("playlist") or default.get("playlist")
    values = []
    for key, fallback in (
        ("brightness", settings.brightness),
        ("fade_ms", settings.fade_ms),
        ("poll_interval_ms", settings.poll_interval_ms),
    ):
        value = device_override.get(key)
        if value is None:
            value = default.get(key)
        values.append(fallback if value is None else value)
    return playlist, float(values[0]), int(values[1]), int(values[2])


def build(
    store: Store,
    settings: Settings,
    device_id: str,
    profile: render.Profile,
    max_clip_bytes: int,
    migrate_url: str | None = None,
) -> dict:
    playlist, brightness, fade_ms, poll_interval_ms = resolve(
        store, settings, device_id
    )
    clip, truncated, missing = (None, False, 0)
    if playlist:
        clip, truncated, missing = render_clip(store, playlist, profile, max_clip_bytes)
    payload = {
        "poll_interval_ms": poll_interval_ms,
        "brightness": brightness,
        "fade_ms": fade_ms,
        "truncated": truncated,
        "missing": missing,
        "clip": clip,
        # one-shot: queued by POST /api/v1/devices/{id}/migrate; the caller takes
        # it, so a preview of the wall cannot swallow a pending move
        "migrate_url": migrate_url,
    }
    version = _sha(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    return {"version": version, **payload}

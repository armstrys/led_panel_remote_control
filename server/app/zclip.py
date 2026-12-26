import struct

MAGIC = b"ZC"
VERSION = 1
PIXEL_FORMAT_RGB332 = 0
BPP = 1
HEADER_BYTES = 8  # magic, version, pixel_format, width, height, frame_count
DURATION_BYTES = 4

# Spec §5: post-scale per-frame durations clamp to >= 10 ms.
MIN_FRAME_MS = 10
# Spec §5: GIF ingest clamps per-frame duration to >= 20 ms.
MIN_GIF_FRAME_MS = 20


def frames_fitting(max_clip_bytes: int, width: int, height: int) -> int:
    """How many whole frames of this geometry fit in the byte budget."""
    per_frame = DURATION_BYTES + width * height * BPP
    return max(0, (max_clip_bytes - HEADER_BYTES) // per_frame)


def scale_durations(base: list[int], total_ms: int | None) -> list[int]:
    """Stretch per-frame durations proportionally to a total hold."""
    if total_ms is None:
        return list(base)
    if len(base) == 1:
        return [max(MIN_FRAME_MS, total_ms)]
    base_total = sum(base)
    scaled = [max(MIN_FRAME_MS, round(b * total_ms / base_total)) for b in base[:-1]]
    # Leftover milliseconds go to the last frame so the total holds exactly.
    scaled.append(max(MIN_FRAME_MS, total_ms - sum(scaled)))
    return scaled


def pack(frames: list[bytes], durations: list[int], width: int, height: int) -> bytes:
    n = len(frames)
    head = struct.pack(
        "<2sBBBBH", MAGIC, VERSION, PIXEL_FORMAT_RGB332, width, height, n
    )
    durs = struct.pack(f"<{n}I", *durations)
    return head + durs + b"".join(frames)


def unpack(data: bytes) -> dict:
    magic, version, pixel_format, width, height, frame_count = struct.unpack_from(
        "<2sBBBBH", data, 0
    )
    assert magic == MAGIC, magic
    assert version == VERSION, version
    assert pixel_format == PIXEL_FORMAT_RGB332, pixel_format
    offset = HEADER_BYTES + DURATION_BYTES * frame_count
    durations = list(struct.unpack_from(f"<{frame_count}I", data, HEADER_BYTES))
    frame_size = width * height * BPP
    frames = [data[offset + i * frame_size : offset + (i + 1) * frame_size] for i in range(frame_count)]
    assert len(data) == offset + frame_count * frame_size, len(data)
    return {
        "version": version,
        "pixel_format": pixel_format,
        "width": width,
        "height": height,
        "frame_count": frame_count,
        "durations": durations,
        "frames": frames,
    }

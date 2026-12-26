"""Turn an uploaded PNG / animated GIF / zip of PNG frames into RGB arrays + durations."""

import io
import posixpath
import re
import zipfile

import numpy as np
from PIL import Image, UnidentifiedImageError

from .zclip import MIN_GIF_FRAME_MS

DEFAULT_FRAME_MS = 1000
_PNG_NAME = re.compile(r"(.+?)(\d+)\.png", re.IGNORECASE)


class IngestError(ValueError):
    pass


def _to_rgb(img: Image.Image) -> np.ndarray:
    # Alpha is composited over black: transparent pixels are unlit LEDs.
    if img.mode in ("RGBA", "LA", "PA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
        return np.asarray(Image.alpha_composite(bg, rgba).convert("RGB"), dtype=np.uint8)
    return np.asarray(img.convert("RGB"), dtype=np.uint8)


def decode(
    data: bytes, max_zip_entries: int, max_extracted_bytes: int
) -> tuple[list[np.ndarray], list[int]]:
    if not data:
        raise IngestError("empty upload")
    if zipfile.is_zipfile(io.BytesIO(data)):
        return _decode_zip(data, max_zip_entries, max_extracted_bytes)
    try:
        img = Image.open(io.BytesIO(data))
    except UnidentifiedImageError:
        raise IngestError("upload is not a PNG, animated GIF, or zip of PNG frames")
    fmt = (img.format or "").upper()
    if fmt == "GIF":
        return _decode_gif(img)
    if fmt == "PNG":
        return [_to_rgb(img)], [DEFAULT_FRAME_MS]
    raise IngestError(f"unsupported format {fmt}: send a PNG, animated GIF, or zip of PNG frames")


def _decode_gif(img: Image.Image) -> tuple[list[np.ndarray], list[int]]:
    frames, durations = [], []
    for i in range(getattr(img, "n_frames", 1)):
        img.seek(i)
        rgb = _to_rgb(img)
        if frames and rgb.shape != frames[0].shape:
            raise IngestError("GIF frames have inconsistent sizes")
        frames.append(rgb)
        delay = int(img.info.get("duration", DEFAULT_FRAME_MS) or DEFAULT_FRAME_MS)
        # Browsers clamp tiny GIF delays; a 0-2 cs delay is a frame nobody sees.
        durations.append(max(MIN_GIF_FRAME_MS, delay))
    return frames, durations


def _decode_zip(
    data: bytes, max_zip_entries: int, max_extracted_bytes: int
) -> tuple[list[np.ndarray], list[int]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            raise IngestError("zip contains no frames")
        if len(infos) > max_zip_entries:
            raise IngestError(f"zip has {len(infos)} entries, limit is {max_zip_entries}")
        declared = sum(i.file_size for i in infos)
        if declared > max_extracted_bytes:
            raise IngestError(
                f"zip expands to {declared} bytes, limit is {max_extracted_bytes}"
            )
        parsed = []
        for info in infos:
            base = posixpath.basename(info.filename)
            m = _PNG_NAME.fullmatch(base)
            if not m:
                raise IngestError(
                    f"zip entry {base!r} is not a numbered .png (expected e.g. frame_000.png)"
                )
            parsed.append((m.group(1), m.group(2), info))
        digit_counts = {len(digits) for _, digits, _ in parsed}
        if len(digit_counts) != 1 or next(iter(digit_counts)) < 2:
            raise IngestError(
                "zip frame names must be zero-padded to a common width of at least 2 digits "
                "(e.g. frame_00.png, frame_01.png)"
            )
        numbers = [int(digits) for _, digits, _ in parsed]
        if len(set(numbers)) != len(numbers):
            raise IngestError("zip contains duplicate frame numbers")
        parsed.sort(key=lambda p: int(p[1]))

        frames: list[np.ndarray] = []
        budget = max_extracted_bytes
        for _, _, info in parsed:
            with zf.open(info) as f:
                raw = f.read(budget + 1)
            budget -= len(raw)
            if budget < 0:
                raise IngestError(f"zip expands beyond {max_extracted_bytes} bytes")
            try:
                img = Image.open(io.BytesIO(raw))
            except UnidentifiedImageError:
                raise IngestError(f"zip entry {info.filename!r} is not an image")
            if (img.format or "").upper() != "PNG":
                raise IngestError(f"zip entry {info.filename!r} is not a PNG")
            rgb = _to_rgb(img)
            if frames and rgb.shape != frames[0].shape:
                raise IngestError("zip frames must all be the same pixel size")
            frames.append(rgb)
    return frames, [DEFAULT_FRAME_MS] * len(frames)

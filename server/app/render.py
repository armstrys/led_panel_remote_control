"""Render pipeline: fit -> rotate -> mirror -> per-panel flips -> gamma -> Bayer -> RGB332."""

from dataclasses import dataclass

import numpy as np

# Same curve as get_team_logos.py process(); reimplemented vectorized.
GAMMA = 2.6

# RGB332 index layout rrrgggbb -> per-channel level counts (r, g, b).
LEVELS = np.array([7.0, 7.0, 3.0], dtype=np.float32)

BAYER8 = np.array(
    [
        [0, 32, 8, 40, 2, 34, 10, 42],
        [48, 16, 56, 24, 50, 18, 58, 26],
        [12, 44, 4, 36, 14, 46, 6, 38],
        [60, 28, 52, 20, 62, 30, 54, 22],
        [3, 35, 11, 43, 1, 33, 9, 41],
        [51, 19, 59, 27, 49, 17, 57, 25],
        [15, 47, 7, 39, 13, 45, 5, 37],
        [63, 31, 55, 23, 61, 29, 53, 21],
    ],
    dtype=np.float32,
)


@dataclass(frozen=True)
class Profile:
    """How one device's wall is laid out. See SPEC.md §3 for the vocabulary.

    width/height: the full physical buffer the driver scans.
    rotation/mirror: how the whole wall sits relative to the authored canvas.
    panel_width/panel_height: one panel's pixels (0 = the buffer is one panel).
    panel_rotations: per panel, in chain order (top-left first, reading order),
        the 180 degree rotation needed to undo an upside-down mounting.
    """

    width: int
    height: int
    rotation: int = 0
    mirror: bool = False
    panel_width: int = 0
    panel_height: int = 0
    panel_rotations: tuple = ()


def rgb332_palette() -> list[tuple[int, int, int]]:
    """The 256 RGB888 colors the client compiles in, indexed by rrrgggbb."""
    out = []
    for i in range(256):
        r, g, b = (i >> 5) & 7, (i >> 2) & 7, i & 3
        out.append((round(r * 255 / 7), round(g * 255 / 7), round(b * 255 / 3)))
    return out


def logical_size(width: int, height: int, rotation: int) -> tuple[int, int]:
    return (height, width) if rotation in (90, 270) else (width, height)


def fit_to_logical(rgb: np.ndarray, lw: int, lh: int) -> np.ndarray:
    """Letterbox into the logical canvas; 1:1 when the source already matches."""
    sh, sw = rgb.shape[:2]
    if (sw, sh) == (lw, lh):
        return rgb
    scale = min(lw / sw, lh / sh)
    nw = max(1, min(lw, round(sw * scale)))
    nh = max(1, min(lh, round(sh * scale)))
    xs = np.minimum(((np.arange(nw) + 0.5) * sw / nw).astype(int), sw - 1)
    ys = np.minimum(((np.arange(nh) + 0.5) * sh / nh).astype(int), sh - 1)
    canvas = np.zeros((lh, lw, rgb.shape[2]), dtype=rgb.dtype)
    ox, oy = (lw - nw) // 2, (lh - nh) // 2
    canvas[oy : oy + nh, ox : ox + nw] = rgb[np.ix_(ys, xs)]
    return canvas


def orient(rgb: np.ndarray, rotation: int, mirror: bool) -> np.ndarray:
    if rotation == 90:
        rgb = np.rot90(rgb, -1)
    elif rotation == 180:
        rgb = np.rot90(rgb, 2)
    elif rotation == 270:
        rgb = np.rot90(rgb, 1)
    if mirror:
        rgb = rgb[:, ::-1]
    return np.ascontiguousarray(rgb)


def orient_panels(image: np.ndarray, profile: Profile) -> np.ndarray:
    """Undo per-panel mountings: flip each upside-down panel in place."""
    if not profile.panel_rotations:
        return image
    pw, ph = profile.panel_width, profile.panel_height
    out = image.copy()
    index = 0
    for row in range(profile.height // ph):
        for col in range(profile.width // pw):
            if profile.panel_rotations[index] == 180:
                tile = np.rot90(image[row * ph : (row + 1) * ph, col * pw : (col + 1) * pw], 2)
                out[row * ph : (row + 1) * ph, col * pw : (col + 1) * pw] = tile
            index += 1
    return out


def quantize_rgb332(rgb: np.ndarray) -> np.ndarray:
    """HxWx3 uint8 RGB -> HxW uint8 RGB332 indices, ordered-dithered."""
    h, w = rgb.shape[:2]
    v = (rgb.astype(np.float32) / 255.0) ** GAMMA * LEVELS
    threshold = BAYER8[np.arange(h)[:, None] % 8, np.arange(w)[None, :] % 8]
    v += (threshold[:, :, None] + 0.5) / 64.0 - 0.5
    q = np.clip(np.rint(v), 0.0, LEVELS).astype(np.uint8)
    return (q[:, :, 0] << 5) | (q[:, :, 1] << 2) | q[:, :, 2]


def render_frame(rgb: np.ndarray, profile: Profile) -> bytes:
    """Physical-size RGB332 frame for one source frame."""
    lw, lh = logical_size(profile.width, profile.height, profile.rotation)
    physical = orient(fit_to_logical(rgb, lw, lh), profile.rotation, profile.mirror)
    physical = orient_panels(physical, profile)
    assert physical.shape[:2] == (profile.height, profile.width), (
        physical.shape,
        profile,
    )
    return quantize_rgb332(physical).tobytes()

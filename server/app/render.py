"""Render pipeline: fit -> rotate -> mirror -> per-panel mounting -> gamma -> Bayer -> RGB332."""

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
        the clockwise correction (0/90/180/270) applied to that panel's slice
        so the picture reads upright. 90/270 swap the panel's mounted size.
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


def panel_layout(profile: Profile) -> dict:
    """Viewer and native grids for a profile with per-panel mountings.

    The physical buffer is a native grid of panel_width x panel_height tiles.
    A panel corrected by 90/270 is mounted on its side, so the viewer grid is
    the native grid turned a quarter turn and each mounted tile is
    panel_height x panel_width. Viewer wall W/H therefore come from the
    mounted sizes, while the byte buffer stays in native orientation.
    """
    if not profile.panel_rotations or not profile.panel_width:
        return {
            "viewer_w": profile.width, "viewer_h": profile.height,
            "across_v": 1, "down_v": 1,
            "mounted_w": profile.width, "mounted_h": profile.height,
            "across_n": 1, "down_n": 1, "odd": False,
        }
    pw, ph = profile.panel_width, profile.panel_height
    if pw <= 0 or ph <= 0 or profile.width % pw or profile.height % ph:
        raise ValueError(
            f"{profile.width}x{profile.height} is not a whole number of {pw}x{ph} panels"
        )
    across_n, down_n = profile.width // pw, profile.height // ph
    count = across_n * down_n
    rots = profile.panel_rotations
    if len(rots) != count:
        raise ValueError(f"panel_rotations needs {count} entries for {count} panels, got {len(rots)}")
    odd_values = [r in (90, 270) for r in rots]
    if any(odd_values) and not all(odd_values) and pw != ph:
        raise ValueError(
            "panel_rotations cannot mix 90/270 with 0/180 on rectangular panels"
        )
    odd = bool(rots) and all(odd_values)
    if odd:
        across_v, down_v = down_n, across_n
        mounted_w, mounted_h = ph, pw
    else:
        across_v, down_v = across_n, down_n
        mounted_w, mounted_h = pw, ph
    return {
        "viewer_w": across_v * mounted_w,
        "viewer_h": down_v * mounted_h,
        "across_v": across_v, "down_v": down_v,
        "mounted_w": mounted_w, "mounted_h": mounted_h,
        "across_n": across_n, "down_n": down_n, "odd": odd,
    }


def viewer_size(profile: Profile) -> tuple[int, int]:
    """The wall's viewer-facing W x H (mounted panel sizes times the grid)."""
    layout = panel_layout(profile)
    return layout["viewer_w"], layout["viewer_h"]


def _rotate_cw(tile: np.ndarray, degrees: int) -> np.ndarray:
    if degrees == 90:
        return np.rot90(tile, -1)
    if degrees == 180:
        return np.rot90(tile, 2)
    if degrees == 270:
        return np.rot90(tile, 1)
    return tile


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
    """Apply each panel's clockwise mounting correction into the native buffer."""
    if not profile.panel_rotations:
        return image
    layout = panel_layout(profile)
    pw, ph = profile.panel_width, profile.panel_height
    mw, mh = layout["mounted_w"], layout["mounted_h"]
    across_v, across_n = layout["across_v"], layout["across_n"]
    out = np.empty((profile.height, profile.width) + image.shape[2:], dtype=image.dtype)
    for index, rotation in enumerate(profile.panel_rotations):
        vr, vc = divmod(index, across_v)
        tile = image[vr * mh : (vr + 1) * mh, vc * mw : (vc + 1) * mw]
        tile = _rotate_cw(tile, rotation)
        if tile.shape[:2] != (ph, pw):
            raise ValueError(
                f"panel {index + 1} rotated {rotation} is {tile.shape[1]}x{tile.shape[0]}, expected {pw}x{ph}"
            )
        nr, nc = divmod(index, across_n)
        out[nr * ph : (nr + 1) * ph, nc * pw : (nc + 1) * pw] = tile
    return out


def unorient_panels(image: np.ndarray, profile: Profile) -> np.ndarray:
    """Undo orient_panels: physical native buffer -> the viewer's wall image."""
    if not profile.panel_rotations:
        return image
    layout = panel_layout(profile)
    pw, ph = profile.panel_width, profile.panel_height
    mw, mh = layout["mounted_w"], layout["mounted_h"]
    across_v, across_n = layout["across_v"], layout["across_n"]
    out = np.empty(
        (layout["viewer_h"], layout["viewer_w"]) + image.shape[2:], dtype=image.dtype
    )
    for index, rotation in enumerate(profile.panel_rotations):
        nr, nc = divmod(index, across_n)
        tile = image[nr * ph : (nr + 1) * ph, nc * pw : (nc + 1) * pw]
        tile = _rotate_cw(tile, (-rotation) % 360)
        if tile.shape[:2] != (mh, mw):
            raise ValueError(
                f"panel {index + 1} unrotated {rotation} is {tile.shape[1]}x{tile.shape[0]}, expected {mw}x{mh}"
            )
        vr, vc = divmod(index, across_v)
        out[vr * mh : (vr + 1) * mh, vc * mw : (vc + 1) * mw] = tile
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
    vw, vh = viewer_size(profile)
    lw, lh = logical_size(vw, vh, profile.rotation)
    physical = orient(fit_to_logical(rgb, lw, lh), profile.rotation, profile.mirror)
    physical = orient_panels(physical, profile)
    assert physical.shape[:2] == (profile.height, profile.width), (
        physical.shape,
        profile,
    )
    return quantize_rgb332(physical).tobytes()

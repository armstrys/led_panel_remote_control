"""Team logos for the LED wall: crop to the mark, centre, pre-invert gamma.

The server applies gamma 2.6 before quantizing to RGB332, so a mid-tone crest
collapses to black. Team marks are pre-processed here so they survive that
curve, then hard-alpha'd so edges are one pixel of colour, not dithered halos.
"""

from __future__ import annotations

from PIL import Image

GAMMA = 2.6
TRIM = 24  # rescale the bottom end so dark outlines do not turn into dither


def dark_variant(url: str) -> str:
    """ESPN serves a dark-background sibling at /500-dark/; prefer it."""
    if not url:
        return url
    if "/500/" in url:
        return url.replace("/500/", "/500-dark/", 1)
    return url


def _curve(gamma: float = GAMMA, trim: int = TRIM) -> list[int]:
    out = []
    for value in range(256):
        level = 255.0 * (value / 255.0) ** (1.0 / gamma)
        if trim:
            level = max(0.0, (level - trim) * 255.0 / (255.0 - trim))
        out.append(max(0, min(255, round(level))))
    return out


def pre_invert_gamma(image: Image.Image, gamma: float = GAMMA, trim: int = TRIM):
    """Apply 255*(v/255)**(1/gamma), then trim the dark end."""
    rgb = image.convert("RGB")
    r, g, b = rgb.split()
    lut = _curve(gamma, trim)
    return Image.merge("RGB", (r.point(lut), g.point(lut), b.point(lut)))


def prep(image: Image.Image, size: int = 20, gamma: float = GAMMA, trim: int = TRIM):
    """Crop to the mark, centre in a square, pre-invert gamma, hard alpha.

    Returns an RGB image on black, `size` x `size`.
    """
    rgba = image.convert("RGBA")
    bbox = rgba.getchannel("A").getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    side = max(rgba.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(rgba, ((side - rgba.width) // 2, (side - rgba.height) // 2))
    rgb = pre_invert_gamma(square, gamma, trim)
    alpha = square.getchannel("A")
    rgb = rgb.resize((size, size), Image.LANCZOS)
    alpha = alpha.resize((size, size), Image.LANCZOS)
    alpha = alpha.point(lambda a: 255 if a >= 128 else 0)
    out = Image.new("RGB", (size, size), (0, 0, 0))
    out.paste(rgb, (0, 0), alpha)
    return out


def fetch(url: str, size: int = 20, timeout: float = 10.0, client=None):
    """Download a crest (dark variant first, falling back on 404), then prep it."""
    import io

    import httpx

    if not url:
        return None
    candidates = [dark_variant(url)]
    if candidates[0] != url:
        candidates.append(url)
    get = client.get if client is not None else httpx.get
    for candidate in candidates:
        try:
            r = get(candidate, timeout=timeout)
            if getattr(r, "status_code", 200) == 404:
                continue
            r.raise_for_status()
            with Image.open(io.BytesIO(r.content)) as im:
                return prep(im, size=size)
        except Exception:  # noqa: BLE001 - a missing crest must not kill a render
            continue
    return None

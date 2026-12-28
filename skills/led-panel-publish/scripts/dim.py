"""Dim an image in RGB332 level space before publishing it.

The wall has no dimmer: the server quantizes to RGB332 (8 red, 8 green, 4 blue
levels) and the board plays those palette indices unchanged. Scaling an RGB
byte after quantization shifts hue on the coarse PWM grid, so dimming belongs
in the renderer, before the upload.

    from dim import scale_levels
    dimmed = scale_levels(image, 0.6)

`scale_levels` recovers each pixel's RGB332 level, multiplies it by `level`,
quantizes to the level the board can actually show, and re-encodes the bytes
with the inverse gamma the server applies (`v**2.6`).
"""

from __future__ import annotations

from PIL import Image

GAMMA = 2.6
LEVELS = (7, 7, 3)


def _lut(max_level: int, scale: float, gamma: float) -> list[int]:
    out = []
    for value in range(256):
        level = (value / 255.0) ** gamma * max_level
        quantized = max(0, min(max_level, round(level * scale)))
        encoded = 255.0 * (quantized / max_level) ** (1.0 / gamma)
        out.append(max(0, min(255, round(encoded))))
    return out


def scale_levels(image: Image.Image, level: float, gamma: float = GAMMA):
    """Return `image` dimmed by `level` (0..1) in RGB332 level space."""
    if not 0.0 <= level <= 1.0:
        raise ValueError("level must be within 0.0-1.0")
    r, g, b = image.convert("RGB").split()
    # each channel uses its own max level; blue has only 4 steps
    return Image.merge(
        "RGB",
        (
            r.point(_lut(LEVELS[0], level, gamma)),
            g.point(_lut(LEVELS[1], level, gamma)),
            b.point(_lut(LEVELS[2], level, gamma)),
        ),
    )

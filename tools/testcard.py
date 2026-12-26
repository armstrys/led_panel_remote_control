"""Generate an orientation + layout test card PNG for a wall of panels.

    uv run --project server python tools/testcard.py card.png [width] [height] [across] [down]

Each panel shows one big letter (white on black, hard-edged so the server's
dither step leaves it crisp) and a corner bracket in its top-left:

  * bracket top-left, letter upright   -> that panel's orientation is right
  * bracket bottom-right               -> the panel's data is rotated 180
  * bracket top-right / bottom-left    -> mirrored instead of rotated
  * letters not in reading order       -> chain order is reversed or swapped

Letters are assigned in chain order, so panel 1 (the one with the controller
plugged in) is "A", panel 2 "B", and so on, reading left to right then down.
A 1px outline around the whole wall shows whether the image spans the seams as
one unbroken rectangle.
"""

import sys

from PIL import Image, ImageDraw, ImageFont

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
BRACKET = 7  # arm length in pixels


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def stamp(img, text, x, y, size):
    """Crisp 1-bit text: render, threshold off the antialiasing, paste."""
    f = font(size)
    left, top, right, bottom = f.getbbox(text)
    tmp = Image.new("RGB", (right - left + 2, bottom - top + 2), (0, 0, 0))
    ImageDraw.Draw(tmp).text((1 - left, 1 - top), text, font=f, fill=(255, 255, 255))
    tmp = tmp.point(lambda v: 255 if v > 96 else 0)
    img.paste(tmp, (x, y))
    return tmp.size


def card(width, height, across, down):
    img = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    pw, ph = width // across, height // down
    size = max(8, int(ph * 0.75))

    index = 0
    for row in range(down):
        for col in range(across):
            x0, y0 = col * pw, row * ph
            label = ALPHABET[index] if index < len(ALPHABET) else str(index + 1)
            # Corner bracket: top-left of this panel's authored area.
            draw.line([(x0 + 1, y0 + 1), (x0 + BRACKET, y0 + 1)], fill=(255, 255, 255))
            draw.line([(x0 + 1, y0 + 1), (x0 + 1, y0 + BRACKET)], fill=(255, 255, 255))
            # Big letter centred in the panel.
            bbox = font(size).getbbox(label)
            stamp(
                img,
                label,
                x0 + (pw - (bbox[2] - bbox[0])) // 2,
                y0 + (ph - (bbox[3] - bbox[1])) // 2,
                size,
            )
            index += 1

    if across > 1 or down > 1:
        draw.rectangle([0, 0, width - 1, height - 1], outline=(255, 255, 255))
    return img


def main():
    args = sys.argv[1:]
    out = args[0] if len(args) > 0 else "card.png"
    width = int(args[1]) if len(args) > 1 else 64
    height = int(args[2]) if len(args) > 2 else 64
    across = int(args[3]) if len(args) > 3 else 1
    down = int(args[4]) if len(args) > 4 else 1
    if width % across or height % down:
        raise SystemExit(f"{width}x{height} is not a whole number of {across}x{down} panels")
    card(width, height, across, down).save(out)
    print(f"wrote {out} ({width}x{height}, {across}x{down} panels)")


if __name__ == "__main__":
    main()

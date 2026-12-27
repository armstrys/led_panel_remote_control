"""Put a one-off card on the wall for a while, then let it lapse.

    uv run python card.py card.png --minutes 10
    uv run python card.py --text "DINNER" --minutes 5

A one-off is just a claim with a short life and the highest priority: 200 beats
a live game (100) and a countdown (80), so the card appears within one
switchboard tick, and when the claim expires the wall returns to whatever was
showing before — no manual cleanup, no "remember to switch it back".
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from pathlib import Path

from claims import claim
from countdown import ACCENT, WHITE, H, W, fit, height, text
from PIL import Image
from publish import publish


def text_card(lines: list[str]) -> Image.Image:
    img = Image.new("RGB", (W, H), (0, 0, 0))
    sized = [(s, fit(s, 26), ACCENT if i == 0 else WHITE) for i, s in enumerate(lines)]
    total = sum(height(s, size) for s, size, _ in sized) + 2 * (len(sized) - 1)
    y = max(0, (H - 3 - total) // 2)
    for s, size, color in sized:
        text(img, W // 2, y, s, size=size, fill=color)
        y += height(s, size) + 2
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="a 64x64 PNG")
    ap.add_argument("--text", action="append", default=[], help="lines (repeatable)")
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--name", default="card")
    a = ap.parse_args()

    if a.image:
        img = Image.open(a.image).convert("RGB").resize((W, H))
    elif a.text:
        img = text_card(a.text)
    else:
        ap.error("give an image or at least one --text")

    path = Path(f"/tmp/card-{datetime.now():%H%M%S}.png")
    img.save(path)
    cid = publish(str(path), a.name, None, 10000, a.name, assign=False)
    until = time.time() + a.minutes * 60
    claim(a.name, a.name, 200, a.minutes * 60 + 5, note=f"one-off until {time.strftime('%H:%M', time.localtime(until))}")
    print(f"card {cid} claimed for {a.minutes:g} min (until {time.strftime('%H:%M', time.localtime(until))})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

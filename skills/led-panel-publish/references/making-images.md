# Authoring content that looks right on the wall

## Pixel pipeline (why some images look wrong)

The server takes your RGB image through, in order: letterbox fit → rotate →
mirror → per-panel flips → **gamma 2.6** → **Bayer 8×8 ordered dither** →
**RGB332** (3 bits red, 3 bits green, 2 bits blue).

Consequences worth designing around:

- **Only 256 colours, with 4 levels of blue.** Flat areas are fine; smooth
  gradients turn into visible dither patterns, which is usually nicer than
  banding but reads as texture up close.
- **Gamma 2.6 crushes the low end.** A pixel authored at 20% grey becomes
  `(0.2)^2.6 × 7 ≈ 0.1` → rounds to black. Anything below roughly 33% of full
  scale is black in the output. Start ramps and "dim" states at ~0.33 and go up.
- **Ramp in the encoded value, not in light.** `level = 0.33 + 0.67·t` produced
  near-even perceived steps (min/max step ratio 1.4×) where an ease-in
  (`t**1.4`) produced 4.6× — slow, then jumpy.
- **Dither means edges shimmer unless they are hard.** Threshold text and
  thin lines to 1-bit (render text, then `point(lambda v: 255 if v > 96 else 0)`)
  instead of shipping antialiased glyphs.
- **1 px details are unreliable.** HUB75 panels are scanned in row pairs; a 1 px
  checkerboard can smear or flicker on glass. Fine for a diagnostic, not for
  artwork.

## Sizing and fit

- Author at the wall size reported by `GET /api/v1/devices` (`width` × `height`).
  Matching exactly means a 1:1 copy — no rescaling at all.
- Any other size is letterboxed and nearest-neighbour scaled (no blur, but hard
  pixel art gets uneven pixel widths). Pick sizes that are integer multiples or
  divisors of the wall when you can.
- Text height: ≥ 12 px at 64×64 for the default bitmap font, ≥ 8 px only for
  short labels.

## Frame budget

```
budget = (max_clip_bytes - 8) // (4 + width * height)
```

| wall | bytes/frame | frames at 131072 |
|---|---|---|
| 32×32 | 1028 | 127 |
| 64×32 | 2052 | 63 |
| 64×64 | 4100 | 31 |
| 128×64 | 8196 | 15 |

Requesting more than the budget gets the trailing frames dropped and
`truncated: true` in the manifest — check it after publishing. To stay inside the
budget with a long animation, send fewer frames and stretch them with the
playlist item's `duration_ms` (a 24-frame clip with `duration_ms: 30000` is a
30-second animation at 1.25 s per frame).

## Timing

- GIF frame delays become per-frame durations, clamped to ≥ 20 ms (browsers do
  the same; 0–2 cs delays are invisible anyway).
- Playlist `duration_ms` is the *total* for the item; per-frame durations are
  scaled proportionally and clamped to ≥ 10 ms, with leftover milliseconds folded
  into the last frame so the total is exact.
- The board plays the clip on absolute deadlines, so a slow frame write never
  accumulates drift — but a clip whose frame durations are shorter than the
  ~31 ms blit time on a 64×64 wall will run slower than authored. 60–80 ms per
  frame is a safe floor at that size.

## Animation ideas that read well on LEDs

- Big, few, high-contrast shapes. Motion at 2–6 px/frame.
- Brightness ramps for "wake up"/"sunrise" (start at 0.33; the display-level fade
  `fade_ms` can also ramp the whole panel).
- Colour cycling across the palette (12 hue steps at ~70 ms looks smooth).
- Counting/scrolling text as a diagnostic: it proves the whole path at a glance.

## Tools in this repo

| Tool | Use |
|---|---|
| `tools/testcard.py out.png W H across down` | orientation + chain-order card (per-panel letter + corner bracket + wall outline) |
| `tools/demo.py --device ID` | publishes ten demo assets as `demo-<name>` playlists |
| `tools/preview.py` | writes PNG/GIF previews from the server's own rendered clips |
| `tools/wake_preview.py` | GIF simulation of a brightness fade |
| `tools/gen_palette.py` | regenerates `client/palette.py` after a palette change |

All of them run from the server's venv: `cd server && uv run python ../tools/<tool>.py`.

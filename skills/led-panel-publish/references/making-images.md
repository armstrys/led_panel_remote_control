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

## Colour is a level space, not a byte space

The palette is **256 colours: RGB332 = 3 bits red, 3 green, 2 blue** (8 × 8 × 4
levels). The matrix is driven with `bit_depth=3`, i.e. 8 PWM steps per channel.
So blue is the weak axis — 4 levels where the driver could show 8.

Because gamma 2.6 is applied *before* quantization, authoring by byte value is a
trap:

| authored RGB | what lands on the glass (measured, dithered) |
|---|---|
| `(0, 120, 0)` — a normal "grass green" | 98% `(0, 36, 0)` — reads as black |
| `(0, 180, 0)` | 83% `(0, 109, 0)`, 17% `(0, 73, 0)` — dark green |
| `(0, 255, 0)` | `(0, 255, 0)` — the only level 7 you ever get |
| `(128, 128, 128)` | `(36, 36, 0)` / `(36, 36, 85)` — near black, yellow-tinted |
| `(150, 150, 150)` | mostly `(73, 73, 85)` — a dim grey, not a mid grey |

**Author in RGB332 levels and invert the gamma:**

```python
def lvl(r, g, b):  # r,g 0-7; b 0-3 (blue is the weak axis)
    return tuple(
        round(255 * (v / m) ** (1 / 2.6)) for v, m in ((r, 7), (g, 7), (b, 3))
    )
```
 That makes level 4 green a
real mid-green instead of a shimmering near-black, and level space is linear
light, so it is also the only place a gradient interpolates honestly.

Consequences that follow:

- **Blue has only 4 levels, so any blue in a green reads as teal.** Turf at
  `lvl(0, 4, 1)` came out mint-teal; `lvl(0, 4, 0)` is grass.
- A "dim" state is a *level choice* (e.g. `lvl(5,6,3)`), never a byte darkening.
- Greys need `lvl(>=4, >=4, ...)`; `(150,150,150)` lands near black.

## Multi-panel layouts

- Four 64×32 panels mounted on their side in a row = **128 × 64 visible, four
  32-px-wide portrait strips** with hard seams at x = 32, 64 and 96.
- Keep every element inside one strip. Text crossing a seam gets cut by 1-2 px
  of dead glass between modules; that reads as a glitch, not a design.
- Give each strip one job (words / number / unit / time) — a strip is a column
  of a poster, not a tiny screen of its own.
- Put a 1 px black gutter between adjacent coloured tiles: bright neighbours
  bleed into each other on the diffuser and the boundary disappears.
- `panel_rotations` takes a clockwise correction per panel in chain order:
  `0`, `90`, `180` or `270`. A 90°/270° mounting swaps that panel's viewer
  dimensions (a 64×32 panel on its side is 32×64), and the server derives the
  viewer wall W/H from the mounted sizes. `PANEL_MOUNTING` in `settings.toml`
  is accepted as the same per-panel axis. Use `tools/commission.py` and
  `references/commissioning.md` rather than guessing the values.
- Design for the worst string: the longest team abbreviation, a 3-digit score,
  `12:59`. Fit with a ladder, then clip deliberately (append `..`) — never let
  a right-aligned label grow into its neighbour.

## Team logos and crests

A crest is the one asset that won't survive being resized and published as-is.
The reusable implementation lives in [`scripts/logos.py`](../scripts/logos.py)
(`dark_variant()`, `prep()`, `pre_invert_gamma()`, `fetch()`); import it or copy
the functions instead of re-deriving the curve.

- **Crop to the mark first.** ESPN/team logos carry big transparent margins;
  `Image.getchannel("A").getbbox()` → crop → centre in a square → resize, or a
  20 px tile is 80% padding.
- **Prefer the dark-background variant.** ESPN's `…/500/<id>.png` has a sibling
  `…/500-dark/<id>.png` drawn for black; it is usually a brighter, simpler mark
  at 20 px. Swap `/500/` → `/500-dark/` and fall back to the original if 404.
- **Pre-invert the gamma for the logo.** The server applies `v**2.6` before
  quantizing, so a mid-tone purple or gold collapses to black. Apply
  `255 * (v/255)**(1/2.6)` (then trim the bottom end, e.g. rescale 24..255 → 0..255)
  to the logo's RGB before publishing. Do NOT do this to text or flat fills.
- **Hard alpha.** Threshold alpha at 128 so edges are one pixel of colour, not
  a halo of dithered half-pixels.
- **Size:** 20 px on a 64×64 gamecast, 28 px on 64×128. Two logos of full tile
  size collide; keep a gutter of at least 2 px.

Adapted from Adafruit's LED Matrix Sports Scoreboard guide, "Prep the Team Logos"
(https://learn.adafruit.com/led-matrix-sports-scoreboard/prep-the-team-logos) —
that guide uses RGB565 + error diffusion, which this server does not; take the
crop and the gamma handling, skip the dithering.

## What the field looks like on a real 64×32 display

From the vendor docs and community write-ups on 64×32 LED boards, the rules that
agree with what we hit here:

- **One hero per screen.** A glance should resolve in ~2 s from across a room;
  four competing stats become noise.
- **Black is the cheapest contrast** — it is LEDs off. Avoid full-colour
  backgrounds; if you must, stroke the text (or darken the band, as the gamecast
  clock band does).
- **Avoid mid-tone pairs.** `#4488ff` vs `#66aaff` look identical at LED
  brightness, especially dimmed at night. Pair a vivid accent with white or with
  a muted grey instead.
- **1-2 px of breathing room** around elements; adjacent bright pixels merge
  through the diffuser.
- **Filled silhouettes beat outlines** at these sizes; an icon should be
  recognisable as a blob before it is recognised as a drawing.
- **Uppercase** small labels — lowercase survives the dither poorly.
- **Judge at real distance**, not zoomed in: the preview page's picture at
  actual size is the honest test, not the 4× nearest-neighbour blow-up.
- **Keep motion slow** (100-500 ms per frame for status changes) and never
  flash the whole panel brightly; it is uncomfortable and costs current.
- **Tight palettes and flat fills** beat gradients — dithering is texture up
  close and blends only from across the room, which is exactly why the smooth
  gradients here are reserved for the one hero number.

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
- Wake-up/sunrise ramps: render a sequence of frames whose RGB332 levels step
  from ~0.33 to 1.0 (use `scripts/dim.py: scale_levels`) — the server/device do
  not dim or fade a clip, so the ramp is part of the content.
- Colour cycling across the palette (12 hue steps at ~70 ms looks smooth).
- Counting/scrolling text as a diagnostic: it proves the whole path at a glance.

## Tools in this repo

| Tool | Use |
|---|---|
| `tools/testcard.py out.png W H across down` | orientation + chain-order card (per-panel letter + corner bracket + wall outline) |
| `tools/commission.py` | commissioned-wall protocol: letter card, self-check, prints `settings.toml` lines (see `references/commissioning.md`) |
| `scripts/logos.py` | team crest prep: crop, dark variant, gamma pre-invert, hard alpha |
| `tools/demo.py --device ID` | publishes ten demo assets as `demo-<name>` playlists |
| `tools/preview.py` | writes PNG/GIF previews from the server's own rendered clips |
| `scripts/dim.py` | `scale_levels(img, level)`: dim in RGB332 level space before publishing |
| `tools/gen_palette.py` | regenerates `client/palette.py` after a palette change |

All of them run from the server's venv: `cd server && uv run python ../tools/<tool>.py`.

## References

- Adafruit, *LED Matrix Sports Scoreboard* — [Prep the Team Logos](https://learn.adafruit.com/led-matrix-sports-scoreboard/prep-the-team-logos) (logo crop and gamma handling; RGB565/error-diffusion specifics do not apply).

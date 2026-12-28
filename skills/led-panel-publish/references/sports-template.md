# Sports scoreboard layout lessons

Reusable composition notes and starter layout for a 64×64 (or 64×128) live
sports scoreboard. Service implementations live outside this spec/toolkit repo.
See also `making-images.md` → "Team logos and crests" and `scripts/logos.py`.

## Probability: one number, one bar

Do not put two percentages on the 64 px line — they collide and read as noise.
Draw **one** probability number (for the home side) plus a horizontal split bar
whose two colours are the club colours. On a 64 px canvas the bar communicates
the balance faster than digits; keep the number as the precise label.

## Logos

- **Size:** 20 px on 64×64, 28 px on 64×128.
- Two full-tile logos collide; keep a gutter of at least 2 px between a logo and
  the score/abbr text.
- Crop to the alpha bbox, centre in a square, pre-invert gamma 2.6, hard-alpha
  threshold — use `scripts/logos.py` (`prep`, `dark_variant`, `fetch`). Prefer
  the `…/500-dark/…` crest variant and fall back to the original on 404.
- Leave the mark out (draw the abbreviation instead) when no crest is available
  or when the tile already has too much ink.

## Text: measure, don't assume

- Scores and the clock must be fitted by measurement: compute the text bounding
  box and shrink the font until it fits the available width, rather than
  assuming a fixed size will hold a 3-digit score.
- Abbreviations can be 2–4 chars; right-align the away/home columns around the
  seam/centre so a long abbreviation cannot grow into the clock.
- Right-align mirrored team rows; never flip the rendered image (it mirrors the
  glyphs).
- Hard-threshold glyphs to 1-bit before publishing (the server's Bayer dither
  turns antialiased edges into speckle).

## Footer states

- **`FINAL` belongs on a footer line**, not between two 3-digit scores at 12 pt:
  there is not enough horizontal room on 64 px and it overprints one of the
  scores.
- Put the **last-play line** (or a short status) on its own small footer row,
  and truncate deliberately with measurement (`..`) before it reaches the edge.
- Pre-game shows the tip/start time in the clock slot; in-game shows period and
  clock between the abbreviations; post-game replaces them with `FINAL` on the
  footer and keeps the final scores as the hero.

## Player-side split (64×128)

The taller canvas buys a per-team row stack: club-colour bar + abbreviation +
large score on one line, a centre divider for period/clock, and the
probability bar at the bottom. Author colours in RGB332 levels
(`lvl(r, g, b)`) so mid-tone club colours survive gamma 2.6.

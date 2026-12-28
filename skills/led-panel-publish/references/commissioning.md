# Commissioning a panel wall

Getting a wall's geometry right with a person in the loop. Do the vocabulary
first, then four short rounds, one question per round, every question answered
from a single picture on the glass.

## Agree on the words first

- **Viewer frame.** "Up" is the ceiling from the position you stand in to look
  at the wall. Everything below is stated in the viewer's frame, never the
  driver's.
- **Rows / columns.** Rows are horizontal bands of panels as the viewer sees
  them (a 1-row, 2-column wall is side by side); columns are vertical bands.
- **Panel numbers.** Chain order, panel 1 = the one the HUB75 IN ribbon lands
  on. The test card prints a letter per panel (`A` = panel 1) so the user can
  name a panel by what they *see*, not by tracing a cable.
- **Rotation value = the correction the server applies, clockwise, to that
  panel's slice** so the picture reads upright. `180` means "turn this panel's
  picture 180°". Stating it as the correction (not the mount) removes the
  ambiguity of whether "90 CW" means the panel is turned that way or should be
  turned that way. Values are `0`, `90`, `180`, `270` in `panel_rotations` /
  `PANEL_ROTATIONS` (or `PANEL_MOUNTING` in `settings.toml`).
- **0°** is therefore a panel that already reads upright with no per-panel
  correction.
- **Mirror** is a separate word, never "flip": `MIRRORED` is diagnosed from the
  bracket corner, not guessed. A mirrored panel is a ribbon/bracket fault, not
  a mounting correction the server can apply.

## The answer alphabet

Short words a user can type without a manual, each prefixed with the panel
letter:

`OK` · `CW` · `CCW` · `180` · `MIRRORED`

e.g. `A OK, B 180`, or `swap A/B` when the letters are not in reading order.

## The four rounds

1. **Declare the wall.** Rows × columns of panels, panel size (native
   `PANEL_WIDTH` × `PANEL_HEIGHT`). Two numbers, no wall needed.
2. **Letters.** Show the letter card; ask which letters are visible and in what
   order left to right / top to bottom. Answers: `reading order`, `reversed`,
   or `swap A/B` — catches chain permutation without asking anyone to trace
   ribbon cables. A permutation that is not reading order is not expressible by
   the server's chain model yet; report it rather than baking it into images.
3. **Orient.** For each panel, ask one of the five words above.
4. **Confirm.** Show one normal upright picture spanning the whole wall (a single
   letter, corner markers, and the seam crossing it) and ask only `OK?`. Nothing
   else is accepted as done.

## Self-check before asking

`tools/commission.py` renders the candidate profile server-side and compares it
to the viewer image (`render.render_frame` → native buffer →
`unorient_panels`). If the simulation says the panel is already upright, never
ask the question; if two candidate corrections produce the same picture (a solid
or symmetric tile), it says so instead of burning a round trip.

```sh
# rounds 1-2 as arguments, card written for round 2
cd server
uv run python ../tools/commission.py --cols 2 --rows 1 --panel-width 64 --panel-height 32 \
    --order "reading order" --answers "A CCW, B CW" --image /tmp/card.png

# publish the letter card, then read the answers back
uv run python ../tools/commission.py --cols 2 --rows 1 --publish \
    --server "$SERVER_URL" --token "$PUBLISH_TOKEN" --device probe --answers "A CCW, B CW"
```

It prints the exact `settings.toml` lines (including the `PANEL_ROTATIONS`
string) instead of leaving people to hand-edit geometry.

## The pitfall that wastes the most round trips

**"Which way is 90?"** is the question that costs the most back-and-forth.
State up front that `CW`/`CCW`/`180` are the *correction the server applies to
the panel's picture*, decided from the viewer's frame — not the direction the
panel was physically turned. Then answer from one letter card, not from memory
of the mounting.

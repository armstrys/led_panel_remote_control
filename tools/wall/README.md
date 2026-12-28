# led_wall — publishers for the matrix wall

Runs from `tools/wall/` in the server repo. The server owns every pixel and the
board is a dumb clip player; this directory is the other half — the things that
decide *what* goes up and *when it changes*.

```sh
cd tools/wall
uv run --with pillow --with httpx --with numpy python sim.py wall4 \
    --geometry 128x64 --screen gamecast
uv run --with pillow --with httpx --with numpy --with pytest pytest test_claims.py test_wall4.py
```

Everything server-side comes from `../../server` (`sim.py` and `wall4.py` put it
on `sys.path`), so run these from the repo rather than from a copy elsewhere.

## The model: lease the wall, don't grab it

One wall, many possible services. The board has a single `assignment` slot and
`PUT /assign` is last-writer-wins, so "every service assigns its own playlist"
turns into a race: whichever loop ticks last wins, and neither knows why.

So: **services never assign.** Each service publishes its own playlist and keeps
a lease (a *claim*) on the wall:

- `claims.py` — `claim(name, playlist, priority, ttl_s)` writes
  `~/.local/state/led-wall/claims/<name>.json`. Renewed every tick.
  Priority, then longest remaining TTL, then name → deterministic winner.
- `switchboard.py` — the only process that calls `assign`. Every 5 s it picks
  the winner and assigns only when the device isn't already there. One HTTP
  write per real change. A winner naming a playlist the server does not know
  (claimed before publishing, or deleted since) falls back instead of stalling
  the wall on the previous content until the lease lapses.
- `card.py` — a one-off: publish an image/text as a short-lived p200 claim.

Claims expire on their own, so a crashed or stopped service releases the wall
without anyone cleaning up. No claim at all → the switchboard's `--fallback`
playlist (currently `idle`: one black frame).

### Priority table

| Priority | Who | Lease | Why |
|---|---|---|---|
| 1000 | manual pick on `/manage` (server claim) | permanent | a human is holding the wall; **Resume automatic** clears it |
| 200 | one-off card (`card.py --minutes N`) | minutes | a human just asked for this |
| 100 | live gamecast | 90 s, renewed | a game in progress beats everything ambient |
| 80 | date-driven event (countdown starter) | 120 s, renewed | withdraws `--grace-min` after its target (default 0) |
| 30 | ambient (clock, weather, sunrise, uptime) | 120 s, renewed | always-on background |

Higher wins. A gamecast preempts a date-driven countdown; when the game goes
final the gamecast withdraws its claim, and the switchboard falls back to the
next winner (or its `--fallback` playlist) within one tick. A countdown starter
withdraws once its target plus grace has passed, so the wall drops to whatever
is next.

### Adding a service

1. Render a 64×64 frame (a Pillow image; see `countdown.py` for the legibility
   rules: nothing under ~16 px, hard-edged text, greys ≥ 140).
2. Publish it with `publish.publish(path, playlist, None, hold_ms, name,
   assign=False)` — uploads, points the playlist, and force-deletes the
   content the playlist used before.
3. Claim on every tick: `claims.claim(name, playlist, priority, ttl_s)`.
4. Loop: render → hash-compare → publish only if changed → claim → sleep.

Claim before publishing, so a publish failure doesn't cost the lease. Catch every
exception and keep looping — the board keeps playing the last clip.

## The 4-across portrait wall (128×64) — `wall4.py`

Four 64×32 panels on their side in a row: **128 wide × 64 tall**, with physical
seams at x = 32/64/96. The seams are hardware, **not a layout grid** — the
design is composed for the whole 128×64 surface and a seam is only something to
watch (a letterform sliced by dead glass reads as a fault, not a style).

| screen | composition |
|---|---|
| `render_countdown(now, target, label)` | `label` / target year header, hero number (amber→red gradient), unit word in mint, clock, a colour bar for the passing hour |
| `render_reached(label)` | `label` centred, a band of four fireworks (magenta, blue, gold, mint) |
| `render_gamecast()` | team + win % on each side, clock centred, the two scores as the hero, down & distance between them, green field strip, win-prob bar |

`TURF = lvl(0, 4, 0)`: blue must be exactly 0 or grass reads teal — blue has
only 4 levels in RGB332.

Live samples: `samples4.py` registers the viewer geometry (128×64, panel 32×64)
and publishes three standalone playlists plus a reel. It also makes a **stand-in
device row per design** (`wall4-countdown`, `wall4-reached`, `wall4-gamecast`) —
the viewer shows one clip per device, so separate rows are how you see them all
at once on the index page (which now draws a thumbnail per row).

The real board declares the native strip and per-panel mounting axis:
`PANEL_WIDTH=64 PANEL_HEIGHT=32 PANELS_ACROSS=1 PANELS_DOWN=4` with
`PANEL_ROTATIONS="90,90,90,90"` (all four mounted on their side) — the server
swaps the viewer grid to the 128×64 surface. `panel_mounting` is accepted as an
alias for `panel_rotations` and `tools/commission.py` prints the exact lines.
For the two-panel 64×64 wall, the declared mounting is `PANEL_ROTATIONS="270,90"`
(panel 1 CCW, panel 2 CW — the verified variant-E buffer). The renderer no
longer needs the publisher-side pre-distortion
(`unwarp`). The stand-in row below is still useful for previewing without the
hardware.

## The 4-panel vertical wall (64×128)

Four 64×32 panels stacked = **64 wide × 128 tall**. Same pixel budget as 128×64
(8192 px) so the frame budget is the same 15 frames per clip.

The bigger canvas buys a fourth stack of text and a palette that isn't just
"white + one accent":

- `countdown_tall.py` — gradient-filled hero number (amber→red), hue-ramped
  top strip, mint unit word, target year, a green→amber→red progress bar for the
  passing hour, faint blue wash behind the header.
- `gamecast_tall.py` — team-colour rows (bar + abbr + big score in the club
  hue), a blended chroma divider, a darkened club-colour band for the clock in
  gold, the field strip, and win probability baked into each team row
  (`CIN 37%` / `IND 63%`).

Both take `--geometry 64x128` in the sim, and both loops grew `--variant 64x128`
so the same services drive the taller wall.

**Colour rules for the bigger canvas** (learned the hard way):

- Author colours as RGB332 *levels* (r 0-7, g 0-7, b 0-3) and invert the server's
  gamma 2.6 (`lvl()` in `countdown_tall.py`). A byte value of 128 lands near
  black; the level space is linear light, so it is also the only place a
  gradient interpolates truthfully.
- Text on a coloured band: darken the band and draw gold. Mid-tone band + dark
  text is unreadable after quantization.
- Draw the mirrored team row by right-aligning text, never by flipping the
  image — a flip mirrors the glyphs.
- Measure before stacking: `fit()` shrinks a line to the canvas, and the
  y cursor advances by measured glyph heights, or the last line slides under
  the progress bar.
- Two labels on one 64 px line only fit without `%` signs once the abbrs are in
  the team rows; at size 9 `IND 63` + `37 CIN` = 56 px. With `%` they total 68
  and overprint.
- `sim.py --rotations` overrides the preset's `panel_rotations` — take the real
  value from the board's manifest poll instead of assuming the 64×64 chain.

Contact sheet: `screens-4panel.png` (countdown ×4 states + gamecast).

## Files

| File | Role |
|---|---|
| `claims.py` | claim files, expiry, priority winner |
| `switchboard.py` | sole assigner; reads claims, assigns on change |
| `countdown.py` | generic countdown renderer (caller target + label; days / hours / minutes) |
| `countdown_loop.py` | countdown starter: publish + claim (`--target`, `--label`, `--level`) |
| `nflgamecast.py` | ESPN NFL → 64×64 gamecast renderer |
| `gamecast_loop.py` | NFL gamecast service: publish + claim, withdraws at final |
| `card.py` | one-off titled card with a timed claim |
| `publish.py` | upload + playlist (+ optional assign) + stale cleanup |
| `preview.py`, `sim.py` | what the board is served / what the wall will look like |
| `test_claims.py` | pytest: priority, expiry, ties, corrupt files, lapse |

## Writing your own service

This repo is the spec and generic toolkit. It ships starter/example services
(`countdown*` parameterized by caller-supplied target + label, `countdown_loop`
adds `--level`; `nflgamecast`, `card`) and starters (`publish.py`, `claims.py`,
`switchboard.py`); a production service implementation can live in its own
repository and import those modules (put `tools/wall/` on `sys.path`). The
switchboard treats it like any other claimant. Reusable layout, logo and
publisher knowledge lives in `skills/led-panel-publish/`
(`references/sports-template.md`, `references/publishers.md`,
`scripts/logos.py`).

## systemd (user)

The one generic unit is checked in under [`deploy/`](deploy/) and points
`WorkingDirectory` at this repo's `tools/wall/`:

```
led-panel-server.service  server on :8090
led-switchboard.service   switchboard.py --device probe --interval 5 --fallback idle
```

`led-switchboard.service` reads `~/.secrets/led-wall.env` (`LED_SERVER` /
`LED_PUBLISH_TOKEN`, with `SERVER_URL` / `PUBLISH_TOKEN` also accepted); the
server reads `~/.secrets/led-panel.env`. `switchboard.py` mirrors local service
claims to the server claims table so `/manage` can show who wants the wall and
honour a human manual claim (priority 1000, permanent). Service units (including
the countdown starter) belong with their implementation and their caller's
`--target`/`--label`/`--level`; copy + edit the example in
[`deploy/README.md`](deploy/README.md), point it at `tools/wall/` rather than
copying the toolkit, and use `Restart=on-failure` for a loop that exits 0 at a
final (see `skills/led-panel-publish/references/publishers.md`).

## Still missing (deliberate)

- **Staleness is not visible on glass.** If a service dies, its claim lapses and
  the wall switches — good — but the frame itself never says "as of 16:05".
  A corner timestamp or a watchdog-inserted `STALE` card would close that.
- **No multi-device routing yet.** The switchboard has one `--device`. With two
  walls it becomes a loop over devices, and claims grow a `device` field.
- **Content rows still accumulate** when a service republishes every minute
  (publish deletes the playlist's previous content, so this only leaks when two
  playlists share content or a playlist is deleted while its content is
  referenced). The `Publisher` helper in `led_panel_remote_control` PR #1 keys
  content by hash to fix this properly.

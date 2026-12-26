# led_panel_remote_control

Server + CircuitPython client for HUB75 LED matrix walls.

Spec: [`SPEC.md`](SPEC.md). Server renders every attached HUB75 panel into a
finished RGB332 `.zclip`; the board only blits bytes.

## Layout

```
server/          FastAPI + numpy/Pillow + sqlite + blob store (Docker build context)
server/app/      config, render, zclip, ingest, store, manifest, main
server/tests/    pytest suite
bench/           blit_bench.py (fps gate), net_probe.py (bare-MCU probe)
client/          what goes on CIRCUITPY: code.py, net.py, palette.py
tools/           deploy_client.sh, gen_palette.py, testcard.py, demo.py, preview.py, wake_preview.py
previews/        PNG/GIF renders of what the wall should show (regenerate with preview.py)
```

## Run the server

```sh
cd server
uv sync
DATA_DIR=/tmp/led PUBLISH_TOKEN=pub DEVICE_TOKEN=dev uv run uvicorn \
    app.main:create_app --factory --port 8080
```

Interactive API docs (the machine-readable contract for agents):
`http://localhost:8080/openapi.json` and `/docs`.

Docker:

```sh
docker build -t led-panel-server server/
docker run -p 8080:8080 -v /srv/led:/data \
    -e PUBLISH_TOKEN=pub -e DEVICE_TOKEN=dev led-panel-server
```

Env: `PORT`, `DATA_DIR`, `DEVICE_TOKEN`, `PUBLISH_TOKEN` (or `PUBLISH_TOKENS`,
comma separated, one key per publisher/agent — revoke individually),
`ALLOWED_DEVICES` (optional comma list; when set, only those device ids may poll
or register), `MAX_CLIP_BYTES` (131072), `DEVICE_MAX_AGE_DAYS` (30),
`MAX_STORAGE_BYTES` (512 MB), `BRIGHTNESS` (1.0), `FADE_MS` (0),
`POLL_INTERVAL_MS` (2000). TLS is out of scope: LAN plaintext HTTP.

```sh
# a house key for you, a separate key for an agent, and only the known boards
DEVICE_TOKEN=... PUBLISH_TOKEN=house-key PUBLISH_TOKENS=agent-key \
  ALLOWED_DEVICES=scoreboard-1,wall-a uv run uvicorn app.main:create_app --factory
```

## Publish (any language, any machine)

```sh
# 1. upload content (PNG, animated GIF, or a zip of zero-padded PNG frames)
CID=$(curl -s -X POST localhost:8080/api/v1/content \
    -H "Authorization: Bearer $PUBLISH_TOKEN" \
    -F file=@score.png -F name=score \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

# 2. define a playlist (duration_ms = total hold for that item; optional)
curl -s -X PUT localhost:8080/api/v1/playlists/scores \
    -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
    -d "{\"items\":[{\"content_id\":\"$CID\",\"duration_ms\":2000}]}"

# 3. assign it (target: default or device:{id}); brightness is optional
curl -s -X PUT localhost:8080/api/v1/assign/device:scoreboard-1 \
    -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
    -d '{"playlist":"scores","brightness":0.6}'
```

Errors are always `{"detail": "<string>"}`. `devices`, `content`, `playlists`
list endpoints make the rest discoverable without leaving the API.

## Tests and palette

```sh
cd server && uv run pytest            # 15 tests, includes the client/server palette check
uv run python ../tools/gen_palette.py  # regenerate client/palette.py after touching render.py
```

## Brightness, fades, and wake-up

Per device, via the same assignment call:

```sh
curl -s -X PUT localhost:8080/api/v1/assign/device:scoreboard-1 \
  -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
  -d '{"brightness":1.0,"fade_ms":30000}'
```

`brightness` is the level (0.0–1.0), `fade_ms` how long the board takes to ramp
to it. The board boots dark and ramps to the first manifest it sees, so
`fade_ms: 30000` is a 30-second wake-up. Omit either field and it is left
unchanged. Env defaults: `BRIGHTNESS`, `FADE_MS`.

Why palette scaling: `rgbmatrix.brightness` is documented as on/off only ("0.0
turns the display off entirely and any other value up to 1.0 turns the display
on fully"), so the client dims by rewriting the 256 palette entries — 6.35 ms
measured on the board — quantized to 32 steps and time-based, so the fade
advances even during one long-held frame.

Preview a fade without hardware:

```sh
cd server
uv run python ../tools/wake_preview.py --playlist demo-hello --fade-ms 30000 \
    --out ../previews/wake.gif     # plays the whole fade in 2 s
```

## Moving a board to another server (remote config)

The board's own address book is `settings.toml` (`SERVER_URL`, `DEVICE_ID`,
`DEVICE_TOKEN`, geometry), which needs USB to edit. To move it without touching
it, have the *current* server tell it where to go:

```sh
curl -s -X PUT localhost:8080/api/v1/assign/device:scoreboard-1 \
  -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
  -d '{"server_url":"http://otherbox:8080"}'
```

At its next poll the board switches host, re-reads the manifest there, and keeps
playing its current clip until the new server answers. The new URL is saved in
`microcontroller.nvm` when the board has any, so it survives a reboot (without
NVM it lasts until the next restart and the board falls back to `settings.toml`).
The new server needs the same `DEVICE_TOKEN` and the device's geometry — it
auto-registers on first poll, with the profile the board reports.

Everything else about a board is already server-side and needs no USB:
playlist and clip, `brightness`, `fade_ms`, `poll_interval_ms` (global env).

## Deploy the client

```sh
tools/deploy_client.sh                # copies code.py, net.py, palette.py to /Volumes/CIRCUITPY
```

`settings.toml` on the board needs `SERVER_URL`, `DEVICE_ID`, `DEVICE_TOKEN`,
the wall geometry, `MAX_CLIP_BYTES` (see `client/settings.toml.example`). The
client is builtins-only: no Adafruit libs, nothing to vendor.

### Multi-panel walls (SPEC §3)

- `PANEL_WIDTH`/`PANEL_HEIGHT` — one panel's pixels (64x32)
- `PANELS_ACROSS`/`PANELS_DOWN` — the wall is that grid of panels; the buffer is
  `(PANEL_WIDTH*PANELS_ACROSS) x (PANEL_HEIGHT*PANELS_DOWN)`
- `PANEL_ROTATIONS` — one entry per panel in **chain order** (panel 1 = the one
  with the controller plugged in, then cable order, reading order): `180` if
  that panel is mounted upside down, else `0`. Example for two stacked 64x32
  panels with the controller-side top panel upside down: `PANELS_DOWN = 2`,
  `PANEL_ROTATIONS = "180,0"`.
- `ROTATION`/`MIRROR` — the whole wall, not individual panels.

Every rotation is applied by the server; the board's driver runs
`serpentine=False` so nothing is flipped twice. `PANEL_ROTATIONS` is *relative*
(0 = reads the same way as the wall's declared orientation, 180 = mounted the
other way up), so it composes with any whole-wall `ROTATION`/`MIRROR` — turning
the whole wall does not make you re-derive the per-panel entries.

What is supported today (`tools/testcard.py` verifies all of it on glass):

| Case | Status |
|---|---|
| Column of panels (`PANELS_ACROSS=1`, any `PANELS_DOWN`) | works — chain order = top to bottom; verified on a 1x2 stack |
| Row of panels (`PANELS_ACROSS=N`, `PANELS_DOWN=1`) | supported by the model and driver maths; not yet seen on glass |
| Grid (`2x2`, ...) | works if the HUB75 chain follows reading order (left to right, then down), which is the layout CircuitPython's `tile` expects; not yet seen on glass |
| Panel size other than 64x32 | address lines derive from panel height (32x16 → 3, 64x32 → 4, 64x64 → 5); untested |
| Whole-wall `ROTATION` 0/90/180/270, `MIRROR` | server-side, unit-tested; only 0/none seen on glass |
| Per-panel 180 (upside-down mounting) | verified on glass |
| Per-panel mirror | not supported — `panel_rotations` takes 0 or 180 only (a mirrored panel is a ribbon fault, not a mounting choice) |
| Panel rotated 90 | not supported — rectangular panels cannot be tiled rotated 90 by the driver |
| Chain order that snakes (a panel cabled out of reading order) | not expressible yet; would need a small permutation in the render step |

### Orientation test card

```sh
cd server
uv run python ../tools/testcard.py /tmp/card.png 64 64 1 2   # width height across down
```

Upload it and assign it to the device. Each panel shows a big letter (chain
order: `A` = panel 1, the controller's panel) and a corner bracket in its
top-left, plus a 1px outline around the whole wall:

| What you see | Meaning |
|---|---|
| bracket top-left, letter upright | that panel's orientation is right |
| bracket bottom-right | that panel's data is rotated 180 |
| bracket top-right / bottom-left | mirrored rather than rotated |
| letters not in reading order | chain order is reversed or swapped |
| outline broken at a seam | content is not spanning the panels as one image |

Letter + bracket answers per-panel orientation and wall layout in one look —
much less eye-watering than colour bands.

## Demo content and previews

```sh
cd server
SERVER_URL=http://<host>:8090 PUBLISH_TOKEN=... \
  uv run python ../tools/demo.py --device <id> --width 64 --height 64
```

Publishes ten assets — static `hello`, `bars`, `checker`, `ramp`; animated
`count`, `bounce`, `rainbow`, `spinner`, `pulse`, `marquee` — each as its own
one-item playlist `demo-<name>`, plus a combined `demo` playlist that is filled
only as far as the device's frame budget allows (31 frames at 64x64, 63 at
64x32; the rest are listed as skipped). Assign any single `demo-<name>` to look
at one asset.

```sh
SERVER_URL=http://<host>:8090 PUBLISH_TOKEN=... \
  uv run python ../tools/preview.py --width 64 --height 64 \
    --panel 64x32 --rotations 180,0 --out ../previews
```

Writes `previews/<name>.png` / `.gif` for every `demo*` playlist by assigning it
to a throwaway `preview-<name>` device, downloading the server's rendered
`.zclip`, and expanding it through the RGB332 palette — the real quantized,
dithered, per-panel-flipped result, with panel flips undone so it looks the way
a viewer sees the wall. Frame durations come from the clip, so the GIFs play at
the wall's pace. Use it to compare against the glass (or to check an orientation
change before deploying).

Iterating: after any run that created the RGBMatrix, a **soft** reload fails
with `ValueError: MTX_CLK in use`. Hard-reset from the REPL:

```
>>> import microcontroller; microcontroller.reset()
```

Serial console is `/dev/cu.usbmodem*` (`/dev/tty.usbmodem*` blocks on macOS).

## Hardware gate — PASSED

Measured on a MatrixPortal S3, CircuitPython 11.0.1, 64x32, `bit_depth=3`, no
panel attached (numbers and caveats in SPEC §6.5):

- `bytearray(131072)` + `Bitmap(64,32,256)`: ok, `mem_free` 2.02 MB → 1.89 MB
- blit: 31.1 ms/frame with matrix + `display.refresh()` = **32 fps** (gate ≥ 12)
- manifest poll steady state 27–41 ms; asset 4112 B in 86 ms

So the RAM-only path stands and no flash/`OnDiskBitmap` fallback is built. The
two bench scripts stay in `bench/` for re-measuring on other hardware:

- `bench/blit_bench.py` — blit fps with the matrix driver (needs the pins, no panel)
- `bench/net_probe.py` — read-only end-to-end probe: WiFi, manifest, ETag 304,
  PSRAM clip buffer, .zclip parse, blit timing; needs only the board + WiFi

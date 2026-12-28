# led_panel_remote_control

**Change what an LED matrix wall is showing without touching it.**

Normally these boards are stuck behind a USB cable: edit CircuitPython on a
laptop, copy files to `CIRCUITPY`, restart, repeat — one board, one machine, one
language, and a physical connection every time the content changes. This project
takes the board out of that loop. A server renders every attached panel into a
finished framebuffer and serves it over HTTP; the board polls, downloads one
clip, and plays it from RAM.

- **No physical connection to change the display.** No USB, no flashing, no file
  copying. The board can live on a wall across the house and you still change
  what it shows from your desk — including which content, how bright, how it
  fades, and which server it talks to.
- **Any language, any program, any agent.** Publishing is three plain HTTP calls
  — upload content, name a playlist, assign it — so it is `curl`, Python, Go, a
  cron job, a dashboard, or an LLM agent. Nothing about it is CircuitPython.
- **The board stops being the bottleneck.** It never decodes, scales, rotates,
  dithers, or composites: the server does that once per panel geometry (rotation,
  mirror, per-panel upside-down mountings) and ships an RGB332 framebuffer. The
  firmware is builtins only — no Adafruit libraries — and just blits bytes.
- **The only limits are network latency and bandwidth.** Clips play locally from
  memory, so playback is jitter-free and a dropped connection leaves the last
  clip running. A change lands at the board's next clip boundary.

Spec: [`SPEC.md`](SPEC.md).

## Layout

```
server/          FastAPI + numpy/Pillow + sqlite + blob store (Docker build context)
server/app/      config, render, zclip, ingest, store, manifest, main
server/tests/    pytest suite
bench/           blit_bench.py (fps gate), net_probe.py (bare-MCU probe)
client/          what goes on CIRCUITPY: code.py, net.py, palette.py, config.py
tools/           deploy_client.sh, push_config.py, gen_palette.py, testcard.py, demo.py,
                 preview.py, wake_preview.py, publisher.py, commission.py
tools/wall/      generic toolkit + test services: claims, switchboard, publish,
                 countdown, one-off cards, deploy/ (systemd units for the
                 generic services)
previews/        PNG/GIF renders of what the wall should show (regenerate with preview.py)
```

**This repo is the spec and generic toolkit.** It ships the server, client,
test/example services, and templates/starters; production service
implementations live in their own repositories and point at `tools/wall/` for
`claims.py`/`publish.py`/`switchboard.py`. Reusable layout, logo and publisher
knowledge lives in `skills/led-panel-publish/`.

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

## Publishing on a timer (a service)

`tools/publisher.py` wraps the three calls and is the reference
implementation for a loop. It uploads **only when the bytes are new** (content
rows are never garbage-collected, so a loop that re-uploads every tick leaks
until 413), reuses the content id for repeated frames, and reports whether it
actually wrote anything — which makes a quiet tick three `GET`s and no writes.

```python
from tools.publisher import Publisher

pub = Publisher(SERVER_URL, PUBLISH_TOKEN)
result = pub.show(image, "scores", "scoreboard-1", hold_ms=12000)
# result.changed is False when the wall already shows exactly this
```

One-off from the shell, printing what the board will render:

```sh
cd server
uv run python ../tools/publisher.py --image card.png --playlist scores \
    --device scoreboard-1 --hold-ms 10000
```

The same rules that make a loop safe — one publisher per device, `hold_ms`
bounding update latency, and saying how old the picture is — are written up in
[`skills/led-panel-publish/references/publishers.md`](skills/led-panel-publish/references/publishers.md).

## Look at what a wall should be showing (no hardware needed)

The wall can be switched off and the board asleep and still you can see what it
*would* display. Open:

```
http://<server>:8080/                → every device that has ever polled
http://<server>:8080/preview/<id>    → one wall, the picture it should show
```

No token is needed, and that is deliberate: the preview shows what is already
lit up on a wall in the room, and a token over plaintext HTTP would not hide it
from anyone who could read the wire. The `/` and `/preview/<id>` pages are
static shells — the browser fetches `/api/v1/preview/*`, which are read-only.
Everything that writes still requires a publish key.

The page shows the clip as a viewer sees it (server-quantized, per-panel
mounting corrections undone), plus its playlist, brightness, clip hash and when
the board was last seen — `offline` only after the server's own window
(`max(60 s, 2 × poll_interval_ms)`), so a slow-polling wall is not called dead.
Preview PNG/GIF 404s are typed: `no assignment` is not `unknown device`.

For scripts, the same data without a page:

```sh
curl localhost:8080/api/v1/preview/devices
curl localhost:8080/api/v1/device/probe/preview
curl -o wall.gif localhost:8080/api/v1/device/probe/preview.gif
curl -o wall.png localhost:8080/api/v1/device/probe/preview.png
```

They are built from the same manifest build the board gets, so the picture is
the served clip — quantized, dithered, per-panel flips undone. `preview.png`
carries `X-Clip-Hash`; `preview.gif` plays at the wall's own frame durations.

## Change things from a browser

```
http://<server>:8080/manage           → devices, content, playlists, assignments, claims
```

### What `/manage` is for

- **What it is** — the human surface for the wall: inventory + control from a
  phone on the LAN, with the wall on or off. If the board is dead you can still
  see what content and playlists exist and what is assigned.
- **The two tiers** — **read** needs no key: `/manage`, `/`, `/preview/<id>`,
  and `GET /api/v1/content`, `/playlists`, `/assignments`, `/claims`,
  `/content/{id}/thumb.png`, `/preview/devices` are public read-only. **Write**
  needs a publish key, asked for in the page and kept in `sessionStorage` only
  (not `localStorage`, not the URL, not a cookie) — the markup holds no
  credential and only edits require it.
- **Ownership** — automation (services + switchboard, `tools/wall/`) owns the
  assignment. A human pick on `/manage` is written as a **manual claim**
  (`name=manual`, priority 1000, no expiry), so the switchboard keeps it
  instead of overwriting it within one tick; the device row says *held by you
  since 20:46* or *auto: gamecast p100*. **Resume automatic** deletes that
  claim and automation takes over again. The read-only **Who wants the wall**
  table lists every live claim (name, playlist, priority, time left, note).
- **Non-goals** — no accounts or multi-tenant auth, no scheduling UI, no
  authoring beyond upload; the agent API stays the full surface.

Every action it performs is the same publish-scoped API call `curl` makes:

- **devices** — pick a playlist, set brightness and fade, save (writes the
  manual claim + assignment); *Resume automatic* drops the claim; *Delete*
  removes the row and the assignment that belonged to it. Clearing a playlist
  instead of choosing one returns the device to the **default** row. The row
  shows the device's frame budget (`max_clip_bytes` → frames), its poll
  interval, the server-reported online state, and `TRUNCATED` / `missing` from
  the same `/preview` call the preview page uses.
- **content** — upload a PNG, GIF or `frame_00.png…` zip, see a thumbnail of
  frame 0, delete. If a playlist uses it, the confirm names those playlists and
  the default action **removes it from them and deletes** (rather than
  orphaning ids with `force=true`).
- **playlists** — expand one to add/remove frames and set per-item duration in
  ms, save, delete; or create a new one. The editor shows the playlist's frame
  total and flags a budget overrun on an assigned device; the server's `PUT`
  also returns `warnings`. Items whose content is gone render as
  *missing — id…*.
- **assignments** — the raw rows (`default` and every `device:<id>`) with *Clear*.

A device whose assignment points at a playlist that no longer exists shows that
name with *missing* next to it rather than a blank dropdown — the state is
broken and should not look idle. A playlist that lost content is counted as
`missing` in the manifest and preview so the wall does not silently lose frames.
This is also the fastest way to clean up the stand-in rows the preview gallery
creates.

## Tests and palette

```sh
cd server && uv run pytest            # includes the client/server palette check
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

The same call sets how often the board checks in, per device:

```sh
curl -s -X PUT localhost:8080/api/v1/assign/device:scoreboard-1 \
  -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
  -d '{"poll_interval_ms":60000}'
```

A wall that changes once an hour does not need to ask every 2 s. This is a
floor, not a schedule: the board only polls between clips, so a 30 s playlist
already makes it poll every 30 s whatever this says. Env default:
`POLL_INTERVAL_MS` (2000); per-device value overrides it, `default` overrides
it for every board without its own. Floor 500 ms — with no clip assigned the
client would otherwise poll in a tight loop.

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

## Pushing config straight to a board

The board's address book (`SERVER_URL`, `DEVICE_ID`, `DEVICE_TOKEN`, geometry)
lives on the device, not on the server — a board must know a server before it can
ask one anything, so a server cannot be the thing that tells it where to go.

The client runs a small config endpoint on the board (port `CONFIG_PORT`, default
8088) and advertises `<device_id>.local` over mDNS:

```sh
# read it
CONFIG_KEY=... tools/push_config.py --host scoreboard-1.local

# push a new server / identity; applied immediately, kept in NVM across reboots
CONFIG_KEY=... tools/push_config.py --host scoreboard-1.local \
    --server-url http://ledbox.local:8080 --device-id scoreboard-1 --device-token "$DEVICE_TOKEN"

# re-declare a re-mounted wall without USB: rotations apply on the next poll
CONFIG_KEY=... tools/push_config.py --host scoreboard-1.local \
    --panel-rotations "270,90" --rotation 0

# sizes/budget persist and reset the board into the new display buffer
CONFIG_KEY=... tools/push_config.py --host scoreboard-1.local \
    --panel-width 64 --panel-height 32 --panels-across 1 --panels-down 2
```

- `PUT /config` accepts `server_url`, `device_id`, `device_token`; it switches
  host immediately (ETag cleared, next poll right away) while the current clip
  keeps playing, and stores the values in `microcontroller.nvm` (if the board has
  NVM; otherwise the push lasts until reboot).
- **Reboot-applied geometry** rides the same record: `panel_width`,
  `panel_height`, `panels_across`, `panels_down`, `panel_rotations` (0/90/180/270),
  `rotation`, `mirror`, `max_clip_bytes`. `rotation`, `mirror` and
  `panel_rotations` apply live on the next manifest poll; sizes and
  `max_clip_bytes` are saved to NVM and reset the board so `code.py` rebuilds
  the display from the merged config. The reply says `reboot: true/false`.
  `tools/push_config.py` has flags for all of them.
- Precedence at boot: NVM record over `settings.toml` (including geometry).
- Every request must carry `Authorization: Bearer $CONFIG_KEY`, the key set in
  the board's `settings.toml`; a wrong or missing key is a 401. A board with no
  `CONFIG_KEY` refuses all pushes — moving a device is a physical-access
  operation until someone provisions one. The key rides plaintext HTTP like the
  rest of the LAN API, so it stops strangers, not a sniffer. Set
  `CONFIG_PORT = 0` in `settings.toml` to disable the endpoint entirely.

**Moving a board without touching it** is a server call, not a board port — the
board already trusts whichever server it polls, so the move authority lives next
to the publish token:

```sh
curl -s -X POST "$SERVER_URL/api/v1/devices/probe/migrate" \
  -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
  -d '{"server_url":"http://192.168.1.142:8091"}'
```

The next manifest carries `migrate_url` once; the board switches, clears its
ETag and saves the new host to NVM. `CONFIG_KEY=… tools/push_config.py --host <board>
--clear` drops the NVM record so `settings.toml` values win again at next boot.

Everything else about a board is already server-side and needs no USB:
playlist and clip, `brightness`, `fade_ms` and `poll_interval_ms` (per device,
via `PUT /api/v1/assign/device:{id}`).

## Deploy the client

```sh
tools/deploy_client.sh                # copies code.py, net.py, palette.py, config.py to /Volumes/CIRCUITPY
```

`settings.toml` on the board needs `SERVER_URL`, `DEVICE_ID`, `DEVICE_TOKEN`,
the wall geometry, `MAX_CLIP_BYTES` (see `client/settings.toml.example`). The
client is builtins-only: no Adafruit libs, nothing to vendor.

### Multi-panel walls (SPEC §3)

- `PANEL_WIDTH`/`PANEL_HEIGHT` — one panel's pixels (64x32)
- `PANELS_ACROSS`/`PANELS_DOWN` — the wall is that grid of panels; the native
  buffer is `(PANEL_WIDTH*PANELS_ACROSS) x (PANEL_HEIGHT*PANELS_DOWN)`
- `PANEL_ROTATIONS` — one entry per panel in **chain order** (panel 1 = the one
  with the controller plugged in, then cable order, reading order): the
  clockwise correction `0`/`90`/`180`/`270` the server applies to that panel's
  slice so it reads upright. Example for two stacked 64x32 panels with the
  controller-side top panel upside down: `PANELS_DOWN = 2`,
  `PANEL_ROTATIONS = "180,0"`. `PANEL_MOUNTING` is accepted as the same axis.
- `ROTATION`/`MIRROR` — the whole wall, not individual panels.

Every rotation is applied by the server; the board's driver runs
`serpentine=False` so nothing is flipped twice. A 90/270 correction means the
panel is mounted on its side: that panel's viewer size swaps (64x32 → 32x64)
and the server derives the wall's viewer W/H from the mounted sizes. Example:
two 64x32 panels mounted on their side, side by side, need `PANELS_DOWN = 2`
(native 64x64 buffer) with `PANEL_ROTATIONS = "270,90"` — the viewer wall is
64x64 and `/preview/{id}` shows it upright by construction.

What is supported today (`tools/testcard.py` / `tools/commission.py` verify it
on glass):

| Case | Status |
|---|---|
| Column of panels (`PANELS_ACROSS=1`, any `PANELS_DOWN`) | works — chain order = top to bottom; verified on a 1x2 stack |
| Row of panels (`PANELS_ACROSS=N`, `PANELS_DOWN=1`) | supported by the model and driver maths; not yet seen on glass |
| Grid (`2x2`, ...) | works if the HUB75 chain follows reading order (left to right, then down), which is the layout CircuitPython's `tile` expects; not yet seen on glass |
| Panel size other than 64x32 | address lines derive from panel height (32x16 → 3, 64x32 → 4, 64x64 → 5); untested |
| Whole-wall `ROTATION` 0/90/180/270, `MIRROR` | server-side, unit-tested; only 0/none seen on glass |
| Per-panel 180 (upside-down mounting) | verified on glass |
| Per-panel 90/270 (side mounting) | supported server-side; mixed 90/270+0/180 on rectangular panels is rejected |
| Per-panel mirror | not supported — a mirrored panel is a ribbon/bracket fault, not a mounting choice |
| Chain order that snakes (a panel cabled out of reading order) | not expressible yet; `tools/commission.py` reports it rather than baking it into images |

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
much less eye-watering than colour bands. For a re-mounted wall use
`tools/commission.py` (see `skills/led-panel-publish/references/commissioning.md`):
it freezes the vocabulary, shows the letter card, self-checks the candidate
profile server-side, and prints the exact `settings.toml` lines.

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

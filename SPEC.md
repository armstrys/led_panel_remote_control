# LED Matrix Display — Client/Server Spec

Version: 0.5 (draft, pre-implementation)

## 1. Goals

- A server stores content and renders it into finished framebuffers for every
  attached display. Clients never decode images.
- Any number of Matrix Portal S3 boards can connect. Each board declares its own
  physical geometry and orientation; the server renders the variant that matches.
- Publishing is an authenticated HTTP API, plus one small reference script.
- The board plays clips locally from memory. Network latency and jitter do not
  affect playback; a dropped connection leaves the last clip playing.
- Server deploys as a single Docker container with a mounted data volume.

### Non-goals (v1)

- Video streaming or per-frame network sync.
- Device-side image decoding, dithering, rotation, or scaling.
- Multi-tenant auth, user accounts, billing.
- Sub-second "live" updates. Content appears on the next poll boundary (§7).
- RGB565, tag-based assignments, device-side clip persistence.

## 2. Architecture

```
        Publisher (any computer / scripts/publish.py)
                │  POST source image + playlist + assignment
                ▼
        ┌───────────────────────────────────┐
        │ Server                            │
        │  - source store (PNG/GIF/zip)     │
        │  - render pipeline (scale, rotate,│
        │    mirror, Bayer dither, quantize)│
        │  - content-addressed .zclip store │
        │  - manifest + assignment logic    │
        └───────────────────────────────────┘
                │  poll manifest (ETag) ──► cheap, usually 304
                │  fetch .zclip blob ─────► only when hash changes
                ▼
        Client (Matrix Portal S3, CircuitPython)
                │
                ▼
        HUB75 panel (physical W×H buffer)
```

## 3. Geometry, layout, and orientation model

Separate **physical** and **logical** geometry so any mounting works. Vocabulary,
in the order a person thinks about it:

| Term | Meaning |
|---|---|
| **panel** | One physical HUB75 matrix, e.g. 64×32: `panel_width` × `panel_height`. |
| **wall** | `panels_across` × `panels_down` identical panels. The **physical buffer** is the wall: `width = panel_width × panels_across`, `height = panel_height × panels_down`. This is exactly what the board's framebuffer holds — row-major, top-left first. |
| **chain order** | Panel 1 is the one the controller is plugged into; panel 2 hangs off panel 1's HUB75 OUT, and so on. The chain fills the wall in reading order: left to right across a row, then the next row down. |
| **logical canvas** | The space content is authored in. `rotation ∈ {0,180}` → the canvas is the wall; `rotation ∈ {90,270}` → the canvas is the wall turned on its side (`height` wide, `width` tall). |
| **display rotation / mirror** | How the whole wall sits relative to the authored canvas. Applies to every panel equally. |
| **panel orientation** | Per panel, in chain order: the clockwise correction (`0`/`90`/`180`/`270`) the server applies to that panel's slice so it reads upright. `panel_rotations = "180,0"` means panel 1 is mounted upside down and panel 2 is upright; `"270,90"` means two panels mounted on their side. Default: every panel `0`. `panel_mounting` is accepted as an alias. |

A panel is **upright** when an upright image written to its part of the buffer
appears upright to a viewer. A panel mounted upside down is not upright, and
gets `180` in `panel_rotations`.

Server render parameters for a device: `width`, `height`, `rotation`
(0/90/180/270, clockwise), `mirror` (bool), `panel_width`, `panel_height`
(optional; without them the buffer is one panel), `panel_rotations` (optional; comma
list of `0`/`90`/`180`/`270`, one per panel in chain order).

`panel_rotations` is **relative**: `0` means that panel reads the same way as
the wall's declared orientation, `180` means it is mounted the other way up,
and `90`/`270` mean it is mounted on its side. A quarter-turn panel swaps that
panel's mounted size (`panel_height` × `panel_width`), so the wall's viewer
W/H are computed from the mounted sizes — the native byte buffer stays a grid
of `panel_width × panel_height` tiles, and all-odd rotations swap the grid
axes. It is independent of the display `rotation`/`mirror` — turning the whole
wall never changes the per-panel entries.

Limits in v1: per-panel mirror is not expressible (a mirrored panel is a
ribbon/bracket fault, not a mounting choice); mixing `90`/`270` with `0`/`180`
on rectangular panels is rejected (`400`); and the panel chain must follow
reading order (left to right, then the next row down). `tools/commission.py`
turns what a person sees into the exact `settings.toml` lines (protocol in
`skills/led-panel-publish/references/commissioning.md`).

Rendering rules, all applied server-side:

1. Logical canvas size from the wall and display `rotation` (see table above).
2. Fit the source into the logical canvas, preserving aspect, letterboxed.
   - If the source already matches the logical canvas exactly: **no resample**,
     1:1 pixel copy.
   - Otherwise: **nearest-neighbor** scaling (deterministic, no blur). No other
     resampling filter in v1.
3. Apply display `rotation` clockwise, then horizontal `mirror` → the image as
   a viewer should see the wall.
4. **Panel orientation**: slice that image into panels in chain order, and for
   each panel whose entry is `180`, rotate that slice 180°. This is the only
   step that touches individual panels.
5. Gamma-correct, ordered-dither, quantize to RGB332 (see §4), pack into
   `.zclip`.

Neither the client nor the panel driver rotates anything. The board's
`rgbmatrix` is created with `serpentine=False` and `tile=panels_down`; a
`serpentine=True` flip would double-apply panel 1's `180`.

### Worked example

Two 64×32 panels stacked, controller plugged into the top panel, top panel
mounted upside down, bottom panel upright:

```toml
PANEL_WIDTH = 64
PANEL_HEIGHT = 32
PANELS_ACROSS = 1
PANELS_DOWN = 2          # wall = 64x64 physical buffer
PANEL_ROTATIONS = "180,0"   # panel 1 (top, controller side) is upside down
ROTATION = 0
MIRROR = false
```

Author a 64×64 image. The server flips the top 32 rows before packing so they
read correctly on the upside-down panel, and leaves the bottom 32 rows alone.
The client draws the buffer straight through.

## 4. Pixel format and clip container

### Pixel format

- **RGB332** (`pixel_format = 0`), the only v1 format: 1 byte/pixel, fixed
  256-color palette compiled into the client. Index layout `rrrgggbb` →
  `r = round(rrr*255/7)`, `g = round(ggg*255/7)`, `b = round(bb*255/3)`.
  A 64×32 frame is 2048 bytes.
- The header keeps a `pixel_format` byte for future formats; RGB565 is not
  implemented in v1.

### Dithering

Ordered **Bayer 8×8** dither in the render pipeline, vectorized (numpy). No
error-diffusion: per-frame error-diffusion shimmers on animated clips. The
gamma-correct-and-quantize logic from `get_team_logos.py` is reimplemented
vectorized, not ported line-for-line.

### `.zclip` container

Little-endian. `bpp = 1` (RGB332).

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0 | 2 | magic | `b"ZC"` |
| 2 | 1 | version | `1` |
| 3 | 1 | pixel_format | `0=RGB332` |
| 4 | 1 | width | uint8, physical width |
| 5 | 1 | height | uint8, physical height |
| 6 | 2 | frame_count | uint16 |
| 8 | 4×N | frame_durations_ms | uint32 each, per-frame hold time |
| 8+4·N | N·W·H·bpp | pixel data | frames in sequence, row-major |

Single 64×32 frame: 8 + 4 + 2048 = 2060 bytes.
Server caps clips at `MAX_CLIP_BYTES` (default 131072).

## 5. HTTP API

Base path `/api/v1`. JSON except assets.

### Auth

`Authorization: Bearer <token>`. Two scopes:

- **Device token** (`DEVICE_TOKEN`): read-only — manifest and assets.
- **Publisher keys**: write — content, playlists, assignments — and accepted
  anywhere the device token is. `PUBLISH_TOKEN` holds one key;
  `PUBLISH_TOKENS` (comma separated) adds more, so each publisher or agent can
  have its own key and be revoked on its own. Both may be set together.
- **Device allow list** (`ALLOWED_DEVICES`, comma separated, optional): when
  set, only those device ids may poll or register; any other id is `403` and is
  not added to the registry. Unset means any id may register, as before.

Keys are compared with a constant-time comparison, and the server refuses to
start without `DEVICE_TOKEN` and at least one publisher key.

The preview routes (§ `preview`), the HTML pages, and the read-only list
routes (`GET /api/v1/content`, `/playlists`, `/assignments`, `/claims`,
`GET /api/v1/content/{id}/thumb.png`) are the deliberate exception: they are
**unauthenticated read-only**, because a token over plaintext HTTP provides no
confidentiality and the data is already on a lit wall. They never write; the
mutating routes stay publish-scoped.

### Errors

Every non-2xx response carries `{"detail": "<string>"}` — one string, never a
list — so any client can surface it verbatim:

| Status | Meaning |
|---|---|
| 400 | validation the schema cannot express (unknown content id, bad rotation, non-zero-padded zip) |
| 401 | missing or malformed `Authorization` header |
| 403 | token lacks the required scope, or device id is not in `ALLOWED_DEVICES` |
| 404 | unknown content, playlist, asset, or device route |
| 409 | content still referenced by a playlist and `force` was not passed |
| 413 | upload over 10 MB, or `MAX_STORAGE_BYTES` reached |
| 422 | request schema/query validation (FastAPI), flattened to a string |

### Device (read scope)

#### `GET /api/v1/device/{device_id}/manifest`

Query: `width`, `height`, `rotation` (0/90/180/270), `mirror` (0/1),
`panel_width`, `panel_height`, `panel_rotations` (see §3),
`max_clip_bytes` (optional; defaults to server `MAX_CLIP_BYTES`).
Header: `If-None-Match: "<version>"` when a manifest is already loaded.

`max_clip_bytes` is the client's frame-buffer RAM budget — the only authority
on how many frames fit its geometry. It is part of the render cache key; when it
changes the truncation changes the clip hash, so the ETag moves naturally.

Response `200`:

```json
{
  "version": "9f3c...",
  "poll_interval_ms": 2000,
  "brightness": 0.75,
  "fade_ms": 30000,
  "truncated": false,
  "missing": 0,
  "clip": {
    "hash": "ab12...",
    "url": "/api/v1/assets/ab12....zclip",
    "frame_count": 12,
    "duration_ms": 1200
  },
  "migrate_url": null
}
```

`clip` may be `null` (display all black). `brightness` optional (`0.0–1.0`).
`fade_ms` is how long the board takes to ramp to `brightness` (0 = instant).
`poll_interval_ms` is this device's resolved check-in floor (see §5 assign).
Because the board boots dark and ramps to the first manifest's brightness, a
large `fade_ms` (e.g. 30000) gives a gentle wake-up sequence.
`truncated` is `true` when frames/items were dropped to fit `max_clip_bytes`
(server logs a warning; client may ignore the field). `missing` is the number of
playlist items that referenced deleted content and were skipped at flatten time.
`migrate_url` is a one-shot server move (§7.5): the manifest poll that carries
it also clears it, so the next manifest has `null` again. A preview of the wall
never takes it.

**ETag semantics:** `version` is a hash of the *resolved manifest* — clip hash,
brightness, fade_ms, poll_interval_ms, truncated, migrate_url. Changing any of them changes `version`. The
`ETag` response header is the quoted form `"<version>"`; the client echoes that
quoted string in `If-None-Match`; the server strips quotes before comparing and
returns `304 Not Modified` on match. `version` in the JSON body is unquoted.

First contact auto-registers the device with the supplied geometry; every poll
updates its profile and `last_seen`. A poll that omits the optional panel fields
(`panel_width`, `panel_height`, `panel_rotations`) leaves the stored panel profile
as it was, so a bare `width`/`height` probe from a tool cannot wipe it. Geometry is validated server-side:
`1 ≤ width,height ≤ 255` (the `.zclip` header stores both as uint8),
`rotation ∈ {0,90,180,270}`, `mirror ∈ {0,1}`. `max_clip_bytes` is clamped to
the server's `MAX_CLIP_BYTES`.

#### `GET /api/v1/assets/{hash}.zclip`

Raw `.zclip` bytes, `Cache-Control: immutable`. `hash` is the **sha256 of the
rendered bytes**, so identical renders across devices share one blob.

### Publisher (write scope)

#### `POST /api/v1/content`

Multipart: part `file` (the upload) + optional text part `name` (defaults to
the uploaded filename).
Accepted uploads:
- single PNG, or animated GIF (each GIF frame becomes a clip frame, frame
  delay → per-frame duration),
- zip of numbered PNG frames; ordering by zero-padded filename (`frame_000.png`,
  `frame_001.png`, …), natural sort. Every entry's numeric suffix must be
  zero-padded to the same width, and that width must be at least 2, else the
  upload is rejected with a clear error. All frames must share one pixel size.

Limits: upload ≤ 10 MB, zip ≤ 500 entries, ≤ 50 MB extracted (reject zip bombs).

Response `201`: `{ "id", "name", "frame_count", "created_at" }`.

Per-frame durations from the upload are the content's **base timing**.
GIF ingest clamps per-frame duration to ≥ 20 ms.

#### `GET /api/v1/content` · `GET /api/v1/content/{id}` · `DELETE /api/v1/content/{id}`

`GET /api/v1/content` is public read-only (`id`, `name`, `frame_count`,
`created_at`); `GET /api/v1/content/{id}` is publish scope. `DELETE` is rejected
with `409` naming the playlists if referenced, unless `?force=true` (orphans the
items) or `?remove_from_playlists=true` (removes the id from those playlists,
then deletes).

#### `PUT /api/v1/playlists/{name}`

```json
{ "items": [ { "content_id": "abc", "duration_ms": 1000 } ] }
```

- `duration_ms` is the **total hold** for that item; the server scales that
  item's per-frame durations proportionally to fit (exact, no frame
  duplication/dropping). Omitted → the content's natural total duration.
  Post-scale per-frame durations clamp to ≥ 10 ms; scaling rounds to the nearest
  millisecond and folds any leftover ms into the last frame.
- The server flattens the playlist into a single clip at **render time** (frames
  concatenated with their effective durations), because the frame budget depends
  on the requesting device's geometry and `max_clip_bytes` — neither is known
  when the playlist is published.
- `PUT` validates structure only (content ids exist, durations positive,
  non-empty items). No frame-budget rejection at publish; the response carries a
  `warnings` list when the summed frame count exceeds the budget of a device the
  playlist is assigned to.
- At render, if the flattened clip exceeds `max_clip_bytes`, **truncate-to-fit**
  on whole-frame boundaries (drop trailing frames/items), log a warning, and set
  `truncated: true`. Nothing fits → `clip: null`.
- Missing/deleted content referenced by a playlist is **skipped** at flatten
  time; an empty result yields `clip: null`.

#### `GET /api/v1/playlists` · `DELETE /api/v1/playlists/{name}`

`GET` is public read-only; `DELETE` needs publish scope.

#### `PUT /api/v1/assign/{target}`

`target` is `device:{device_id}` or `default`.
Body: `{ "playlist": "scores", "brightness": 0.5, "fade_ms": 30000,
"poll_interval_ms": 60000 }` — partial update; omitted fields are left
unchanged. Setting only `brightness`, `fade_ms` and/or `poll_interval_ms` (no
`playlist`) is allowed.

Brightness, fade and poll interval are per-device, resolved as device override →
`default` assignment → env default (`BRIGHTNESS` 1.0, `FADE_MS` 0,
`POLL_INTERVAL_MS` 2000), and included in the manifest ETag. Resolution uses
the manifest's device id, so `default` is the fallback assignment and its
values cover every device without an override. `poll_interval_ms` is `500 ≤
v ≤ 3600000`: it is a floor on how often the board checks in, not a schedule —
the client only polls between clips, so a long playlist already stretches the
interval. The floor exists because a device with no clip polls in a loop.

Resolution: `device:{id}` → `default`. If neither resolves, `clip: null`.

#### `GET /api/v1/devices` · `DELETE /api/v1/devices/{device_id}`

Registered devices: id, last geometry, tags-free profile, last_seen, assignment.
`DELETE` drops the row and its `device:{id}` assignment (`404` if unknown).

#### `POST /api/v1/devices/{device_id}/migrate`

Body `{ "server_url": "http://host:port" }` (http/https, ≤ 200 chars), publish
scope. Queues a one-shot move that the device's next manifest carries as
`migrate_url`; the board switches host, clears its ETag and saves it to NVM.
This is the supported way to point a board at another server; the board's own
LAN config port requires its `CONFIG_KEY` (§7.5).

#### `GET /api/v1/assignments` · `DELETE /api/v1/assign/{target}`

Every assignment (`target`, `playlist`, `brightness`, `fade_ms`,
`poll_interval_ms`) and a way to clear one. `GET` is public read-only; `DELETE`
needs publish scope.

#### `GET /api/v1/claims` · `PUT /api/v1/claims/{name}` · `DELETE /api/v1/claims/{name}`

Who wants the wall. `GET` is public read-only; `PUT`/`DELETE` need publish
scope. A claim is `{name, playlist, priority, expires_at, note, created_at,
source}`; `expires_at: null` is permanent. A human pick on `/manage` writes
`name=manual`, `priority=1000`, `ttl_s=null`.

#### `GET /api/v1/content/{content_id}/thumb.png`

First frame of the content as a PNG thumbnail, public read-only.

#### `GET /manage`

Self-contained browser dashboard (content, playlists, devices, assignments,
claims). Served unauthenticated like `/` and `/preview/{id}`: reads load with no
key (public read-only API), while a publish key is asked for only to edit and
kept in `sessionStorage`. A human pick writes the permanent manual claim so the
switchboard keeps it; *Resume automatic* deletes it.

#### `GET /api/v1/device/{device_id}/preview` · `preview.png` · `preview.gif`

What this device **would** be served, for looking at when the wall is off —
built from the same `manifest.build` call the board makes, so it cannot drift
from the glass. **Unauthenticated, read-only** (see the note below). All three
are `404` for a device id that has never polled, and `.png`/`.gif` are `404`
when no clip is assigned.

- **`preview`** — JSON: `playlist`, `brightness`, `fade_ms`,
  `poll_interval_ms`, `clip` (the manifest's hash/frame_count/duration_ms),
  `truncated`, `missing`, and `online`/`age_s` from `last_seen` (online = seen
  within `max(60 s, 2 × poll_interval_ms)`, so a wall moved to a slow poll
  interval is not called off between its check-ins). `geometry` is a
  human-readable line for a page.
- **`preview.png?frame=N`** — one frame as PNG, `X-Clip-Hash` response header.
  RGB332 indices are re-expanded through the client palette **and the per-panel
  flips are undone**, so it is the viewer's view, not the raw framebuffer.
  `frame` is clamped to the clip's range.
- **`preview.gif`** — the whole clip at the wall's own frame durations; a
  still clip is a one-frame GIF.

`GET /` and `GET /preview/{device_id}` serve two self-contained HTML pages
(no external CSS/JS/fonts) that poll these routes: the list of devices, and one
wall large enough to read. `GET /api/v1/preview/devices` is the public device
list they use (id, geometry, `last_seen`, `assignment`, `online`,
`poll_interval_ms`, `max_clip_bytes`). PNG/GIF `404` bodies distinguish
`{"detail": "no assignment"}` from `{"detail": "unknown device"}`.

**Why no token:** a token over plaintext HTTP hides nothing from anyone who can
read the wire, and this data is already lit up on a wall in the room. Requiring
a publish (write-scope) key to *look* was the worse trade. Keep this surface
read-only: it must never grow device tokens, content management, or anything
that mutates state. Same footing as the board's `/config` endpoint (§7.5).
The preview routes ignore an `Authorization` header entirely — sending one
changes nothing.

**Decision (PR #20 / #21):** the same reasoning applies to the inventory the
`/manage` page reads when the board is off, so `GET /api/v1/content`,
`GET /api/v1/content/{id}/thumb.png`, `GET /api/v1/playlists`,
`GET /api/v1/assignments` and `GET /api/v1/claims` are deliberately public
read-only too. They expose only inventory names/counts/ids/thumbnail bytes — no
tokens, no secrets, no mutation. Everything that writes (upload, playlist
PUT/DELETE, assign, claims PUT/DELETE, device delete, content delete) stays
publish-scoped.

## 6. Server storage, rendering, and GC

- Data under `DATA_DIR`: `data.db` (sqlite), `sources/` (originals),
  `blobs/` (rendered `.zclip`).
- **Blob files are named by sha256 of the rendered bytes** (`blobs/<hash>.zclip`).
  A separate sqlite table maps `(source_id, width, height, rotation, mirror,
  pixel_format)` → blob hash so variants render once and identical renders
  dedupe across devices.
- Rendering is lazy: a variant is produced the first time a device asks, then
  reused.
- **GC:** no background thread — run a pass at startup and lazily after writes.
  Keep blobs referenced by the current variant of any device seen within
  `DEVICE_MAX_AGE_DAYS` (default 30); delete unreferenced blobs older than a
  grace window (default 1 h). Devices not seen within `DEVICE_MAX_AGE_DAYS` are
  pruned. Over `MAX_STORAGE_BYTES` (default 512 MB): evict oldest unreferenced
  blobs first, then reject the upload.
- Docker: single image, `EXPOSE 8080`, volume `/data`; env `PORT`, `DATA_DIR`,
  `PUBLISH_TOKEN`, `DEVICE_TOKEN`, `MAX_CLIP_BYTES`, `DEVICE_MAX_AGE_DAYS`,
  `MAX_STORAGE_BYTES`, `BRIGHTNESS`, `FADE_MS`, `PUBLISH_TOKENS`,
`ALLOWED_DEVICES`. TLS is out of scope; LAN plaintext HTTP only.

## 6.5 Hardware measurements (2026-12-26, CircuitPython 11.0.1, MatrixPortal S3)

Measured with `bench/blit_bench.py` and `bench/net_probe.py` against a live
server, board only (no HUB75 panel attached), 64x32 RGB332, `bit_depth=3`:

| Check | Result |
|---|---|
| `bytearray(131072)` + `Bitmap(64,32,256)` | ok, `mem_free` 2.02 MB -> 1.89 MB |
| blit write loop, no matrix driver | 20.8 ms/frame (48 fps), 10.1 us/pixel |
| blit write loop with matrix + `display.refresh()` | 31.1 ms/frame, **32 fps** (refresh adds ~1 ms) |
| gate `>= 12 fps` | **PASS** -> RAM-only path stands, no flash/BMP fallback |
| manifest poll, steady state | 27-41 ms (304 in ~30 ms) |
| manifest poll, first after boot | 38-1273 ms (cold ARP/DNS; not per poll) |
| asset 4112 B fetch | 86 ms (~380 kbit/s) |
| full round trip (publish -> manifest 200 -> asset -> parse -> play) | works; content swap picked up at the next poll boundary |

CircuitPython constraints found, worth keeping in mind for client code:

- `del bytearray[a:b]` raises `TypeError`; slice-assign or rebuild instead.
- Dict literals with unpacking (`{"a": 1, **other}`) are a `SyntaxError`.
- After a `rgbmatrix` instance has been created, a **soft** reload fails with
  `ValueError: MTX_CLK in use` (pins are not released). Iterate with a hard
  reset (`import microcontroller; microcontroller.reset()` in the REPL).
  This is also why `microcontroller.reset()` is the only recovery path in `code.py`.
- Serial console is on `/dev/cu.usbmodem*` (opening `/dev/tty.*` blocks on macOS).

## 7. Client implementation (CircuitPython)

### Files on the board

- `code.py` — main loop and state machine.
- `settings.toml` — config.
- `lib/` — `adafruit_matrixportal`, `adafruit_requests`. (`adafruit_bitmap_fetch`
  is **not** needed; the client never decodes images.)
- A generated RGB332 palette table compiled into the client.

### `settings.toml`

```toml
CIRCUITPY_WIFI_SSID = "..."
CIRCUITPY_WIFI_PASSWORD = "..."
SERVER_URL = "http://ledbox.local:8080"   # LAN plaintext HTTP
DEVICE_ID = "scoreboard-1"
DEVICE_TOKEN = "..."
PANEL_WIDTH = 64
PANEL_HEIGHT = 32
PANELS_ACROSS = 1
PANELS_DOWN = 1
PANEL_ROTATIONS = ""    # per panel, chain order, clockwise correction 0/90/180/270
PANEL_MOUNTING = ""     # optional alias for PANEL_ROTATIONS
ROTATION = 0            # whole wall: 0/90/180/270 clockwise
MIRROR = false          # whole wall horizontal flip
MAX_CLIP_BYTES = 131072   # frame-buffer budget, sent as max_clip_bytes
```

Changing mounting = edit `settings.toml` (or push geometry via `/config`, which
applies live rotations and resets for sizes); server renders the new variant.

### Main loop

1. Connect WiFi, set up display and preallocated `displayio.Bitmap(W, H, 256)`
   + 256-entry RGB332 palette.
2. At a **clip loop boundary** (after a full clip cycle) and only if
   `poll_interval_ms` has elapsed since the last poll: `GET manifest` with
   `Authorization` and `If-None-Match`.
   - `304` → continue playing.
   - `200` → if `clip.hash` differs from the loaded hash, download `.zclip`
     into a preallocated bytearray, parse the header with `struct`, keep frame
     offsets + durations.
3. Play locally: for each frame write `W*H` bytes into the Bitmap, hold for
   `frame_durations_ms`, loop.
4. Polling happens only between loops, never mid-animation — no blocking HTTP
   in playback. Worst-case update latency = clip duration + poll interval.

### Blit path (measurement gate — blocking)

Default v1 is **RAM-only**: preallocated Bitmap + a Python per-pixel write loop
over `W*H` bytes per frame, zero flash writes.

`bench/blit_bench.py` was run on real hardware (§6.5): 32 fps with the matrix
driver attached, so the gate below passed and the flash-backed path is not
built. Gate:

- **≥ 12 fps full-frame** → RAM-only stands.
- **< 12 fps** → fall back to the flash-backed path: server additionally serves
  a paletted BMP (Adafruit-friendly dialect) per frame; client writes the clip
  to CIRCUITPY via atomic tmp+rename **only when the hash changes**, plays with
  `displayio.OnDiskBitmap` (C-speed). Accepted trade-off: flash writes on every
  content change — fine at scoreboard update rates, revisit if content changes
  more than every few seconds.

Preconditions the benchmark confirms on the board:
- **CircuitPython target** = the version flashed on the board (read
  `boot_out.txt` / `sys.implementation.version`); use the matching folder from
  the ESPN bundle. Target 9.x or newer.
- **PSRAM enabled**: `bytearray(131072)` must succeed alongside the Bitmap (the
  benchmark prints `gc.mem_free()` and fails loudly if it cannot allocate).

Default content: up to 60 frames at 64×32.

### Timing and error handling

- `time.monotonic()` with absolute deadlines.
- WiFi reconnect; retry HTTP with capped exponential backoff.
- Never blank on transient error: keep playing the last loaded clip and retry
  indefinitely.
- `microcontroller.reset()` only on unrecoverable errors (e.g. MemoryError).
- No per-frame allocation in the playback loop.
- **Brightness** is applied by scaling the 256-entry palette, not with
  `rgbmatrix.brightness` (which is on/off only: "0.0 turns the display off
  entirely and any other value up to 1.0 turns the display on fully"). A full
  repalette costs ~6 ms on the board (measured), so levels are quantized to 32
  steps and only reapplied when the step changes. The fade is time-based and
  advances between frames, so it works with a single long-held frame; boot
  starts dark at level 0 and ramps to the first manifest's brightness over
  `fade_ms`.
- Preview of a fade without hardware: `tools/wake_preview.py` scales one
  rendered frame through the same 32 levels and writes a short GIF.
- Boot behavior: panel is black for ~1–2 s while it connects and downloads the
  first clip; nothing persists across reset in v1.

### Memory budget

- One preallocated clip buffer (`MAX_CLIP_BYTES`), one Bitmap + palette.
- Peak well under ESP32-S3 2 MB PSRAM. No clip writes to flash in the default
  path.

## 7.5 Pushing config straight to the board

Where the board is served from cannot come from a server — the board has to know
a server before it can ask one anything. So that config lives on the device and
is pushed directly to it over the LAN:

- The client runs a tiny HTTP endpoint on `CONFIG_PORT` (default 8088):
  - `GET /config` → `server_url`, `device_id`, `device_token_set`, `pushed`,
    and the read-only geometry in use.
  - `PUT /config` → any of `server_url`, `device_id`, `device_token`, and the
    geometry keys `panel_width`, `panel_height`, `panels_across`, `panels_down`,
    `panel_rotations` (0/90/180/270), `rotation`, `mirror`, `max_clip_bytes`.
    Identity and live geometry (`rotation`/`mirror`/`panel_rotations`) apply
    immediately (ETag cleared, next poll immediate); sizes and `max_clip_bytes`
    are stored in `microcontroller.nvm` and reset the board so `code.py`
    rebuilds the display from the merged config (`reboot: true` in the reply).
    Everything persists in NVM, so it survives a reboot.
- The board advertises `<device_id>.local` and `_ledpanel._tcp` over mDNS when
  the firmware supports `mdns`, so the pusher does not need its address.
- `tools/push_config.py` is the stdlib-only pusher; `--clear` (`PUT
  {"clear": true}`) drops the NVM record so `settings.toml` wins again at boot.
- The primary way to move a board is server-side: `POST
  /api/v1/devices/{id}/migrate {"server_url"}` (publish scope). The next
  manifest carries `migrate_url` exactly once; the board switches host, clears
  its ETag and saves it to NVM. The config endpoint stays as the fallback for a
  board whose server is gone.
- Both routes require `Authorization: Bearer $CONFIG_KEY`, the key declared in
  the board's `settings.toml`; a missing or wrong key is a 401. A board with no
  `CONFIG_KEY` refuses every push, so moving a device needs physical access
  until a key is provisioned. Plaintext bearer over LAN HTTP: it keeps strangers
  out, not a sniffer (§5).
- Precedence at boot: NVM record over `settings.toml`.

## 8. Reference publisher script

`tools/publisher.py` — `Publisher` (httpx) plus a one-shot CLI. `SERVER_URL` and
`PUBLISH_TOKEN` from env or flags. `show(image, playlist, device, hold_ms)`
uploads content, sets the playlist, and assigns to a device; publishing one
image to playlist X **replaces** it with a single-item playlist.

A **service** (a loop, a cron) must not re-upload every tick: `POST /content`
always mints a new id and §6's GC never deletes content rows, so a loop would
leak a row and a source PNG per tick until `MAX_STORAGE_BYTES`. `Publisher`
therefore keys content by the sha256 of the uploaded bytes
(`get_or_create`, with an optional JSON registry so a restart remembers), and
`show` returns `changed: false` without writing anything when the playlist
already holds that content with that hold and the device is already assigned
to it. It does not arbitrate between two services: **one publisher per device**
is a deployment rule, not something the helper can enforce.

See `skills/led-panel-publish/references/publishers.md` for the rules that make
a loop safe.

## 9. Notes and open questions

- **Blit fps** is unmeasured until the gate in §7 runs on real hardware.
- **Update latency is uncapped**: a long clip delays a content change by its own
  duration plus the poll interval. No server-side clip-duration cap.
- **Client hash→blob cache** (avoid re-downloading a clip after assignment
  flips back) — later, not v1.
- **Streaming**: out of scope.
- **Server tests** (minimal pytest): render determinism per rotation/mirror,
  `.zclip` header round-trip, ETag/304, playlist duration scaling,
  truncate-to-fit budget behavior.
- **Docker**: build for the host architecture (only matters for the numpy wheel).

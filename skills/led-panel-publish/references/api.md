# led_panel_remote_control — API reference

Base path `/api/v1`. JSON everywhere except asset downloads. Auth is
`Authorization: Bearer <token>`: `DEVICE_TOKEN` is read-only (manifest, assets);
publisher keys (`PUBLISH_TOKEN`, or several via `PUBLISH_TOKENS`) write and are
also accepted on the read endpoints. When the server sets `ALLOWED_DEVICES`, a
device id outside that list gets `403` from the manifest endpoint and is not
registered.

Every error body is `{"detail": "<one string>"}`.

## Geometry vocabulary

| Term | Meaning |
|---|---|
| panel | one HUB75 matrix, `panel_width` × `panel_height` (e.g. 64×32) |
| wall / physical buffer | the grid of panels: `width` = panel_width × panels_across, `height` = panel_height × panels_down |
| chain order | panel 1 = the one with the controller plugged in, then cable order, filling the wall left→right then top→bottom |
| logical canvas | what you author in: the wall, or turned on its side when `rotation` is 90/270 |
| display `rotation` / `mirror` | how the whole wall sits vs the authored canvas (0/90/180/270 clockwise, mirror = horizontal flip) |
| `panel_rotations` | per panel in chain order, `0`/`90`/`180`/`270` — the clockwise correction that makes that panel read upright, e.g. `"180,0"` or `"270,90"` (also accepted as `panel_mounting`) |

Rendering order (all server-side): logical canvas (viewer W/H from mounted
panel sizes) → fit source (letterbox, nearest-neighbour unless exact match) →
rotate → mirror → slice into panels and apply `panel_rotations` → gamma 2.6 →
Bayer 8×8 dither → RGB332 → `.zclip`. A `90`/`270` panel is mounted on its
side: the native buffer stays `panel_width × panel_height` tiles, the viewer
grid swaps axes for all-odd panels, and a mixed 90/270 + 0/180 on rectangular
panels is `400`.

## Device (read scope)

### `GET /api/v1/device/{device_id}/manifest`

Query: `width`, `height` (1–255), `rotation` (0/90/180/270), `mirror` (0/1),
`max_clip_bytes` (optional, clamped to the server's `MAX_CLIP_BYTES`),
`panel_width`, `panel_height` (optional, must divide the buffer evenly),
`panel_rotations` (optional comma list of 0/90/180/270, one per panel;
`panel_mounting` is an alias).

Header: `If-None-Match: "<version>"`.

`200`:

```json
{
  "version": "9f3c…",
  "poll_interval_ms": 2000,
  "truncated": false,
  "missing": 0,
  "clip": {
    "hash": "ab12…",
    "url": "/api/v1/assets/ab12….zclip",
    "frame_count": 12,
    "duration_ms": 1200
  },
  "migrate_url": null
}
```

- `version` hashes the resolved manifest (clip hash, poll_interval_ms,
  truncated, missing, migrate_url). The `ETag` header is the quoted form; the server
  strips quotes from `If-None-Match`. `304 Not Modified` when it matches.
- `clip` may be `null` → display black.
- `truncated: true` → frames were dropped to fit `max_clip_bytes`.
- `missing` → how many playlist items reference deleted content (skipped, but
  counted so a broken playlist is visible).
- `migrate_url` is a one-shot: queued by `POST /api/v1/devices/{id}/migrate`
  and handed out exactly once (the next manifest has it `null` again, with a
  different `version`). The board switches host, clears its ETag and saves it to
  NVM.
- `poll_interval_ms` is a floor, not a schedule: the board only polls between
  clips, so a 30 s playlist already polls every 30 s.
- There is no `brightness`/`fade_ms`: dim by authoring at a lower RGB332 level
  before upload (`scripts/dim.py`), and make a wake-up an animated clip whose
  frames ramp the level.
- The poll also registers the device and refreshes its stored profile and
  `last_seen`.

### `GET /api/v1/assets/{hash}.zclip`

Raw clip bytes, `Cache-Control: immutable`. `hash` is the sha256 of the rendered
bytes, so identical renders share one blob.

`.zclip` (little-endian):

| Offset | Size | Field |
|---|---|---|
| 0 | 2 | magic `b"ZC"` |
| 2 | 1 | version = 1 |
| 3 | 1 | pixel_format = 0 (RGB332) |
| 4 | 1 | width (uint8) |
| 5 | 1 | height (uint8) |
| 6 | 2 | frame_count (uint16) |
| 8 | 4 × N | frame_durations_ms (uint32 each) |
| 8 + 4N | N × W × H | RGB332 pixel data, row-major |

RGB332 index = `rrrgggbb`; palette entry = `(round(rrr*255/7),
round(ggg*255/7), round(bb*255/3))`.

## Publisher (write scope)

### `POST /api/v1/content`

Multipart: `file` (PNG, animated GIF, or a zip of PNG frames) + optional text
`name` (defaults to the filename). Zip entries must be `…NN.png` with one common
zero-padded width of at least 2 digits, same pixel size. Response `201`:
`{id, name, frame_count, created_at}`. Limits: upload ≤ 10 MB, zip ≤ 500 entries,
≤ 50 MB extracted.

### `GET /api/v1/content` · `GET /api/v1/content/{id}` · `DELETE /api/v1/content/{id}`

`GET /api/v1/content` (id, name, frame_count, created_at) is public read-only.
`GET /api/v1/content/{id}` (with base durations) is publish scope.
`DELETE` → 409 while a playlist references the content, unless
`?force=true` (orphans it) or `?remove_from_playlists=true` (removes the id from
those playlists first, then deletes).

### `PUT /api/v1/playlists/{name}`

```json
{ "items": [ { "content_id": "abc", "duration_ms": 1000 } ] }
```

`duration_ms` = total hold for that item, scaled proportionally across the
item's frames (min 10 ms each, leftover ms folded into the last frame). Omitted
→ the content's own timing. Flattening happens at render time, so the frame
budget is not rejected here; the response carries `warnings` when the summed
frame count exceeds the budget of a device the playlist is assigned to.
Non-empty `items`, existing content ids, positive durations.

### `GET /api/v1/playlists` · `DELETE /api/v1/playlists/{name}`

`GET` is public read-only; `PUT`/`DELETE` need publish scope.

### `PUT /api/v1/assign/{target}`

`target` is `device:{id}` or `default`. Body — all fields optional, omitted ones
are unchanged:

```json
{ "playlist": "scores", "poll_interval_ms": 60000 }
```

Resolution: `device:{id}` → `default` → `clip: null`. Poll interval resolves
device override → default assignment → `POLL_INTERVAL_MS` env (2000), floor
500 ms. The body has no `brightness`/`fade_ms` fields; dimming lives in the
authored content (RGB332 level space).

### `GET /api/v1/devices`

Registered devices with `id`, `width`, `height`, `rotation`, `mirror`,
`max_clip_bytes`, `panel_width`, `panel_height`, `panel_rotations`, `last_seen`
and resolved `assignment`.

### `DELETE /api/v1/devices/{id}`

Drops the device row and its own `device:{id}` assignment. `404` if unknown.

### `POST /api/v1/devices/{id}/migrate`

```json
{ "server_url": "http://192.168.1.142:8091" }
```

Publish scope. Queues a one-shot move: the device's next manifest carries
`migrate_url`, the board switches, clears its ETag and writes the host to NVM.
`server_url` must be `http(s)://` and ≤ 200 chars (`400`), device must exist
(`404`). This is the supported way to point a board at another server; the
board's LAN config port requires its own `CONFIG_KEY` (see the repo README).

### `GET /api/v1/assignments` · `DELETE /api/v1/assign/{target}`

List every assignment (`target`, `playlist`, `poll_interval_ms`) and clear one.
`GET` is public read-only; `DELETE` needs publish scope.

### `GET /api/v1/claims` · `PUT /api/v1/claims/{name}` · `DELETE /api/v1/claims/{name}`

Who wants the wall. `GET` is public read-only and returns live claims
(`name`, `playlist`, `priority`, `expires_at` — `null` means permanent —
`note`, `created_at`, `source`). A human pick on `/manage` writes
`name=manual`, `priority=1000`, `ttl_s=null`; services mirror their local
claims with `source=service`. `PUT` body
`{playlist, priority, ttl_s, note, source}` needs publish scope; `DELETE` drops
a claim ("Resume automatic").

### `GET /api/v1/content/{id}/thumb.png`

First frame as a PNG thumbnail, public read-only. `404` if the content or its
source is gone.

### `GET /healthz`

Unauthenticated `{"status":"ok"}`.

## Unauthenticated surface (read-only by design)

`GET /`, `GET /manage` (the human dashboard — reads load with no key; it asks
for a publish key only to edit and keeps it in `sessionStorage`),
`GET /preview/{device_id}`, `GET /api/v1/preview/devices` (includes
`max_clip_bytes` and `poll_interval_ms`), `GET /api/v1/device/{id}/preview{,.png,.gif}`
(png/gif 404 detail is `no assignment` vs `unknown device`), and the read-only
`GET /api/v1/content`, `/playlists`, `/assignments`, `/claims` and
`/content/{id}/thumb.png`. None of them return tokens, and none write.

## Server env

`PORT`, `DATA_DIR`, `PUBLISH_TOKEN`, `DEVICE_TOKEN`, `MAX_CLIP_BYTES` (131072),
`DEVICE_MAX_AGE_DAYS` (30), `MAX_STORAGE_BYTES` (512 MB),
`POLL_INTERVAL_MS` (2000).

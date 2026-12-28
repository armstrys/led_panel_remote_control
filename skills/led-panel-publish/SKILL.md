---
name: led-panel-publish
description: Publish images, animations, playlists and content-encoded dimming/wake ramps to an LED matrix wall through its HTTP API (the led_panel_remote_control server). Use this whenever the user wants something shown, posted, put, pushed, displayed or changed on an LED matrix, LED panel, HUB75 wall, scoreboard, matrix display, or MatrixPortal board; when they ask what is currently on a display, want to blank or dim it, want a wake-up sequence, or want a sunrise-style ramp; and whenever they mention a display server, panel, wall, clip or playlist in an LED context — even if they never say "publish".
---

# Publishing to an LED matrix wall

The wall is a dumb renderer: the board boots, polls a manifest, downloads one finished clip, and loops it from RAM. You never deploy code, never touch the board, and never talk to it directly. You publish content to the server; the board picks it up at its next clip boundary.

Everything here is plain HTTP, so `curl` works from any machine and any language.

## 1. Find the server and the wall

```sh
: "${SERVER_URL:?}"; : "${PUBLISH_TOKEN:?}"
curl -s "$SERVER_URL/healthz"                                    # {"status":"ok"}
curl -s -H "Authorization: Bearer $PUBLISH_TOKEN" "$SERVER_URL/api/v1/devices"
```

If `SERVER_URL` or `PUBLISH_TOKEN` is unset, ask the user for them — don't invent values. `$SERVER_URL/openapi.json` is the machine contract; `references/api.md` is the same in prose.

Each device entry carries the profile you need: `id`, `width` × `height` (the whole wall's pixel buffer), `rotation`, `mirror`, `panel_width`/`panel_height`/`panel_rotations`, `max_clip_bytes`, and its current `assignment`. If the list is empty, no board has polled yet — ask the user for the device id (it is `DEVICE_ID` in the board's `settings.toml`).

Pick a target: `device:{id}` for one board, `default` for every board without its own assignment. When the user just says "the display" and there is exactly one device, use it and say which one you used.

For a human at a browser, `$SERVER_URL/manage` is the human surface for the wall: inventory (content, playlists, devices, assignments, who wants the wall) read without a key, and control from a phone on the LAN even with the board off. A publish key is asked for only to edit and kept in `sessionStorage`; a human pick is a permanent claim (priority 1000) that outranks the switchboard, with **Resume automatic** to drop it. Non-goals: no accounts/multi-tenant auth, no scheduling UI, no authoring beyond upload — the agent API stays the full surface. `$SERVER_URL/preview/{device_id}` shows what a board is served, no key needed.

## 2. Size the content to the wall

Author at the wall's `width` × `height` (64×64 for two 64×32 panels stacked, 64×32 for one panel). The server letterboxes and nearest-neighbour scales anything else, so a mismatch is survivable but gives black bars or mangled pixel text.

Frames also have to fit the board's RAM:

```
budget = (max_clip_bytes - 8) // (4 + width * height)
```

63 frames at 64×32, 31 at 64×64, 127 at 32×32. A playlist whose flattened frames exceed that budget is truncated — trailing frames dropped, `truncated: true` in the manifest, a warning in the server log. That is the quiet way an animation ends up cut in half, so check the total before you publish.

## 3. Make the content

- **Static**: one PNG.
- **Animated**: an animated GIF (each frame's delay becomes its duration, clamped to ≥20 ms), or a zip of PNG frames named with zero-padded numbers of one common width — `frame_00.png`, `frame_01.png`, … . Non-padded names or mixed widths are rejected with a 400.
- **Text**: threshold to hard 1-bit pixels. The pipeline dithers (Bayer 8×8 after gamma 2.6), so antialiased edges turn into speckle. Keep glyphs ≥ 12 px tall at 64×64.
- **Dim scenes**: anything under about 33% of full scale quantizes to black in RGB332 after gamma. Dim in the renderer, in RGB332 level space, before uploading — `scripts/dim.py: scale_levels(image, level)` multiplies each channel's level and re-quantizes; do not ask the server/device to dim. A "sunrise" is an animated clip whose frames ramp the level (start near 0.33, not 0) — a linear ramp in the encoded value looks even (measured 1.4× min/max step) while an ease-in looks jumpy (4.6×).
- **Logos/crests**: crop to the mark, prefer the dark variant, pre-invert gamma — see `references/making-images.md` → "Team logos and crests" and `scripts/logos.py`.
- **Sports scoreboards**: one probability number + bar, measured score/clock fitting, `FINAL` on a footer line, logo sizing/gutters — see `references/sports-template.md`.
- **Timing**: a playlist item's `duration_ms` is the *total* hold; the server scales the content's per-frame durations proportionally (≥10 ms per frame). Omit it to keep the content's own timing. Stretching is how a 24-frame clip becomes a 30-second sunrise. A single-frame clip loops on its own, so one image with the default 1 s hold already stays on the wall until it is reassigned — set a long `duration_ms` only when you also want the loop period long.

`references/making-images.md` has the pixel pipeline in detail (including the **Team logos and crests** section), plus the repo's generators (`tools/testcard.py`, `tools/demo.py`, `tools/commission.py`) if you are working inside the project. When a wall was physically re-mounted, follow `references/commissioning.md` (vocabulary + four rounds) rather than guessing rotation values.

If this is a **repeating** publish (a loop, a cron, a scoreboard service), read `references/publishers.md` first — it covers what makes a loop safe: reusing content ids, not fighting another publisher for the device, and saying how old the picture is.

## 4. Publish in three calls

```sh
# 1. upload -> content id
CID=$(curl -s -X POST "$SERVER_URL/api/v1/content" \
  -H "Authorization: Bearer $PUBLISH_TOKEN" \
  -F file=@card.png -F name=card | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

# 2. put it in a playlist (duration_ms optional, total hold for that item)
curl -s -X PUT "$SERVER_URL/api/v1/playlists/scores" \
  -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
  -d "{\"items\":[{\"content_id\":\"$CID\",\"duration_ms\":3000}]}"

# 3. assign it
curl -s -X PUT "$SERVER_URL/api/v1/assign/device:scoreboard-1" \
  -H "Authorization: Bearer $PUBLISH_TOKEN" -H 'content-type: application/json' \
  -d '{"playlist":"scores"}'
```

Playlist `PUT` replaces the playlist of that name, so republishing to the same name is safe and idempotent. Reuse a playlist name the user already has only when they asked to change it; otherwise pick a descriptive one.

## 5. Verify what the board will render, before and after

The manifest is per-device and depends on the exact profile, so build the query from the device entry you read in step 1 — a wrong profile (especially `panel_rotations`) renders a different variant and your verification lies.

```sh
curl -s "$SERVER_URL/api/v1/device/scoreboard-1/manifest?width=64&height=64&rotation=0&mirror=0&max_clip_bytes=131072&panel_width=64&panel_height=32&panel_rotations=180,0" \
  -H "Authorization: Bearer $PUBLISH_TOKEN"
```

Read `clip.frame_count`, `clip.duration_ms` and `truncated` from the reply. `clip: null` means nothing is assigned (or the playlist is empty/deleted) and the wall is blank. With `ETag` / `If-None-Match` the endpoint answers `304` when nothing changed.

To check actual pixels, download `clip.url`, unpack the `.zclip` (header layout in `references/api.md`), and expand the RGB332 bytes through the 256-colour palette — or run `tools/preview.py` from the repo, which writes PNG/GIF previews of the wall's view.

## 6. Dimming, wake-up, poll interval, blanking

- **Dimming is in the content.** The board/server have no brightness or fade field: the 8-level PWM grid changes hue when you scale the palette after quantization, so a dim picture is authored at lower RGB332 levels before upload. Use `scripts/dim.py: scale_levels(image, level)` (multiplies in level space and re-quantizes); a service can expose its own `--level 0.6`.
- **Wake-up/sunrise** is a normal animated clip whose frames step the level from ~0.33 to 1.0 (≤31 frames at 64×64 inside the frame budget), then a held bright frame. No `fade_ms`, no client-side fade state.
- **Poll interval** is per device in the assign call: `{"poll_interval_ms":60000}` (floor 500 ms, default 2000). It is a floor on how often the board checks in, not a schedule — the board only polls between clips, so raising it slows a wall that is already playing long clips and buys nothing. Raise it for a wall that changes rarely and shares a weak network; leave it at 2 s for anything a person is waiting on.
- **Blank the wall**: delete the playlist the device is assigned (`DELETE /api/v1/playlists/{name}`) — resolution then yields `clip: null`. Assigning a playlist containing a solid black image also works and is easier to undo. Whichever you pick, say when it takes effect (see the latency note) — do not tell the user the board has already switched, because it only polls at clip boundaries.
- **Delete content** only when it is unused; `DELETE /api/v1/content/{id}` answers 409 while a playlist still references it unless you pass `?force=true` (the playlist then skips that item at render time).

## 7. Things that surprise people

- **Latency is bounded by the clip, not the poll interval.** Always tell the user when a change will appear, and never claim the board has already switched unless you waited past its next boundary.  The board polls at clip loop boundaries, so a change lands within clip duration + ~2 s. A 30-second sunrise can take 30 seconds to show a new assignment. Keep clips short when the user expects quick changes, and tell them what to expect.
- **Moving a board is a server call, not a board port.** `POST /api/v1/devices/{id}/migrate` with `{"server_url": "..."}` (publish scope) queues a one-shot move that the board applies on its next manifest. The board's own LAN config endpoint (port 8088) requires its own `CONFIG_KEY` — a publish key gets a `401` there, and it is not the way to move a board. That port does accept geometry now (`tools/push_config.py --panel-rotations ...`): rotations/mirror apply live on the next poll, while sizes/max_clip_bytes persist in NVM and reboot the board into the merged config.
- **Per-panel mounting is 0/90/180/270** (`panel_rotations` in chain order, or `PANEL_MOUNTING` on the board); 90/270 swap that panel's mounted size and the server derives the wall's viewer W/H from the mounted sizes. A mixed 90/270 and 0/180 on rectangular panels is rejected (`400`). Use `tools/commission.py` to turn what you see into the exact `settings.toml` lines.
- **Errors are always `{"detail": "<string>"}`** — 400 validation, 401 missing token, 403 wrong scope, 404 unknown, 409 referenced content, 413 too large / storage full, 422 schema. Surface the string; don't guess the cause.
- **Tokens**: `PUBLISH_TOKEN` writes and can also read manifests and assets; the board's device token is read-only. Never put the device token in a playlist or asset URL — send it as a header.
- **Devices register themselves** on their first poll, so a brand-new device shows up in `/api/v1/devices` only after it has connected once.
- **Clips never touch the board's flash**: they live in a preallocated RAM buffer, so a reboot blanks the panel for a second or two and then restarts the clip from frame 0. The only thing kept in NVM is the small pushed config record (server_url / device_id / device_token), which is why a moved board stays moved.

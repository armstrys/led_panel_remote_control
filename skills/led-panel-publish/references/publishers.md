# Publishing repeatedly: services and one-offs

A one-off is a clip that stays on the wall until something else replaces it. A
service is a loop that re-renders on a timer — a scoreboard, a clock, a
dashboard tile. Both go through the same three calls, but a loop that ignores
the points below degrades in ways that are hard to see: duplicate content, a
device that fights another device's publisher, or a wall quietly showing a game
that ended an hour ago.

`tools/publisher.py` implements this section as a `Publisher` class; read it as
the reference implementation of the advice here.

## The three problems a loop has

**1. Re-uploading unchanged bytes leaks content.** `POST /api/v1/content`
always mints a new id, and the server's GC never deletes content rows — only
rendered blobs, variants and device records. A loop that uploads every tick
adds a row and a source PNG every tick, forever, until it hits
`MAX_STORAGE_BYTES` and every publish starts answering 413.

Publish on change, and reuse the id when the bytes are the same:

```python
cid, uploaded = pub.get_or_create(image, "scores")   # uploads only when new
```

`get_or_create` hashes the uploaded file and keeps a small registry
(`.publisher-registry.json` beside the tool by default, so a restarted service
still knows its ids), then confirms the id still exists. An unchanged frame is
a dict lookup and a `GET`, no upload.

**2. Only one playlist per device.** `PUT /api/v1/assign/device:{id}` is a
single slot with last-writer-wins semantics. Two services that both assign to
one device will fight, and the loser never learns why its content vanished.

Either give each service its own `--device`, or put one function in charge of
assignment and let services publish playlists only. `Publisher.show` is safe to
call repeatedly — it returns `changed: false` without writing when the playlist
already holds exactly that content with that hold and the device already points
at it — but it does **not** arbitrate between two services. That is a design
choice above the helper.

**3. Nothing says the content is old.** The board plays its last clip forever.
If ESPN goes down or a service dies, the wall looks alive and is lying. Write
the time into the frame itself (a corner stamp — a service can put `16:05` next
to a label) or have a watchdog reassign a "stale since …" playlist after a
timeout. Either way decide it deliberately; "it will keep showing the last
thing" is not a state you want to discover during a game.

## A service loop

```python
import time
from tools.publisher import Publisher

pub = Publisher(SERVER_URL, PUBLISH_TOKEN)

while True:
    result = pub.show(render(), "scores", "scoreboard-1", hold_ms=12000)
    if result.changed:
        print("published", result.content_id)
    time.sleep(10)
```

- **Catch and continue.** One failed fetch or one 500 must not kill the loop;
  the board keeps playing the last clip while you retry. Log the exception and
  sleep again.
- **`hold_ms` also bounds latency.** The board polls only at clip boundaries,
  so a change lands within `hold_ms + poll_interval_ms` (2 s default). A screen
  that should look live needs a short hold — 10–15 s for a scoreboard. A long
  hold is for slow content (a forecast, a sunrise) and makes the wall slow to
  respond to `assign`.
- **Still one upload when nothing changed.** Comparing the rendered image to
  the last one is cheaper than hashing if rendering is expensive; the helper's
  hash registry already does it after rendering.
- **Dim in the renderer, not at the wall.** The device/server have no
  brightness or fade control; scale in RGB332 level space before publishing
  (`scripts/dim.py: scale_levels(image, level)`) and make a wake-up a clip whose
  frames step the level.

## Settling on a final board without a restart loop

A game-day service should hold its final scoreboard for a while, then **step
aside and exit 0** so the switchboard falls back to the next winner or its
ambient/`--fallback` playlist. Two guards make that safe under systemd:

```python
saw_live = False
final_since = None

# on each tick after fetching the game:
if state == "post" and not saw_live:
    withdraw("gamecast")          # started after the game was already final:
    return 0                      # never claim, never restart-loop
if state == "post":
    final_since = final_since or time.time()
    if time.time() - final_since >= final_hold:
        withdraw("gamecast")
        print("final held; stepped aside", flush=True)
        return 0
elif state == "in":
    saw_live = True
    final_since = None
```

Keep renewing the claim while holding the final board; withdraw it before
exiting. In the systemd unit use **`Restart=on-failure`** (not `Restart=always`):
the service exits 0 on purpose, and `always` restarts it seconds later, which
re-claims the same priority and bounces the wall between the final board and
the fallback every tick. A `saw_live` flag also prevents a service started after
the game has ended from claiming the final board at all.

User systemd units do **not** inherit `~/.local/bin`, where `uv` is installed
on the wall host. Put `Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin`
in the unit (or a `10-path.conf` drop-in), otherwise `ExecStart=/usr/bin/env uv
...` dies with `uv: No such file or directory`.

## A one-off

`cd server && uv run python ../tools/publisher.py --image card.png --playlist
scores --device scoreboard-1` uploads, sets the playlist and assigns, then
prints what the board will render.

- **The clip loops.** A single image with `hold_ms` 10000 is re-shown every ten
  seconds — indistinguishable from static, and it keeps the board's response to
  `assign` inside that window.
- **To blank the wall**, delete the playlist the device is assigned
  (`DELETE /api/v1/playlists/{name}`) or assign a playlist holding a black
  image.
- **To leave and come back**, keep the playlist name: re-publishing to the same
  name replaces its items, so the board picks the new content up at its next
  boundary with no reassign.

## Check what the board will actually render

Read the device profile first — geometry, `max_clip_bytes`, panel fields — and
build the manifest query from it. A query with the wrong profile renders a
different variant and your verification is of a wall that does not exist.

```python
dev = pub.device("scoreboard-1")          # or None: it has never polled
manifest = pub.manifest("scoreboard-1")   # uses the registered profile
manifest["clip"]["frame_count"], manifest["truncated"]
```

- `truncated: true` means the playlist exceeded the frame budget and trailing
  frames were dropped — the quiet way an animation ends up cut in half. Budget
  is `(max_clip_bytes - 8) // (4 + width * height)`; 31 frames at 64×64,
  63 at 64×32, 15 at 128×64.
- To check pixels, download `clip.url` and expand through the RGB332 palette
  (`tools/preview.py` does this, and undoes per-panel flips). **Compare the
  served bytes to the bytes you would get from a fresh render only after the
  same quantization** — server-rendered frames are gamma-corrected, dithered
  and quantized, so a decoded frame will never equal a freshly drawn PIL image.
  Compare the published content hash instead.
- A device that has never polled has no entry in `/api/v1/devices`, so there
  is no profile to build a manifest query from. Assigning to it is fine (the
  assignment is stored against `device:{id}` before the board exists), but
  verification has to wait for the first poll.

## Preflight checklist

1. `GET /api/v1/devices` → the device id exists and its `assignment` is yours.
2. Render at the device's `width` × `height`, and keep frames inside the
   budget.
3. `show(...)` → `changed` tells you whether anything was written.
4. `manifest(...)` → `clip.frame_count`, `clip.duration_ms`,
   `truncated: false`.
5. Wait `hold_ms + 2 s` before telling anyone the wall has switched.
6. Leave a way to notice staleness: a timestamp in the frame, or a watchdog.

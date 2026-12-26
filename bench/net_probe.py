"""Bare-microcontroller probe: needs only the board, WiFi, and the server.

No HUB75 panel, no rgbmatrix, no third-party libs. Copy to CIRCUITPY/code.py
alongside client/net.py (and client/palette.py if you like), then read the
serial console. Checks, in order:
  1. WiFi connect
  2. manifest fetch (zero-lib HTTP) + ETag replay -> 304
  3. PSRAM: bytearray(CLIP_BYTES) + streaming .zclip download
  4. .zclip header parse
  5. blit gate: full-frame write loop into a displayio.Bitmap
"""

import gc
import json
import os
import time

import displayio
import socketpool
import wifi

import net

CLIP_BYTES = int(os.getenv("MAX_CLIP_BYTES", 131072))
W = int(os.getenv("PANEL_WIDTH", 64))
H = int(os.getenv("PANEL_HEIGHT", 32))
ROTATION = int(os.getenv("ROTATION", 0))
MIRROR = 1 if str(os.getenv("MIRROR", "false")).lower() in ("true", "1") else 0
FRAMES = 20
GATE_FPS = 12


def main():
    ssid = os.getenv("CIRCUITPY_WIFI_SSID")
    password = os.getenv("CIRCUITPY_WIFI_PASSWORD")
    host, port = net.split_url(os.getenv("SERVER_URL", ""))
    device_id = os.getenv("DEVICE_ID", "probe")
    auth = {"Authorization": "Bearer " + os.getenv("DEVICE_TOKEN", "")}

    gc.collect()
    print("mem_free start:", gc.mem_free())
    print("target:", host, port, device_id, f"{W}x{H} r{ROTATION} m{MIRROR}")

    wifi.radio.connect(ssid, password)
    print("wifi:", wifi.radio.ipv4_address)
    pool = socketpool.SocketPool(wifi.radio)

    path = (
        f"/api/v1/device/{device_id}/manifest?width={W}&height={H}"
        f"&rotation={ROTATION}&mirror={MIRROR}&max_clip_bytes={CLIP_BYTES}"
    )
    t0 = time.monotonic()
    status, headers, body = net.get(pool, host, port, path, auth)
    print(f"manifest: {status} in {(time.monotonic() - t0) * 1000:.0f} ms (cold)")
    # CircuitPython rejects dict literals like {**a, "b": c}; build them by hand.
    replay = {"Authorization": auth["Authorization"], "If-None-Match": headers["etag"]}
    for i in range(3):
        t0 = time.monotonic()
        s_i, h_i, _ = net.get(pool, host, port, path, replay)
        print(f"  poll {i + 1}: {s_i} in {(time.monotonic() - t0) * 1000:.0f} ms")
    print("etag:", headers.get("etag"))
    print("body:", body.decode() if body else "<empty>")
    if status == 304 or not body:
        print("no manifest body; stopping")
        return

    if headers.get("etag"):
        status2, _, body2 = net.get(pool, host, port, path, replay)
        print("replay with If-None-Match:", status2, "body bytes", len(body2))

    manifest = json.loads(body)
    clip = manifest.get("clip")
    if not clip:
        print("clip is null (assign a playlist first)")
        return

    # The gate's memory precondition: the clip buffer must fit in PSRAM
    # alongside the Bitmap.
    gc.collect()
    try:
        buf = bytearray(CLIP_BYTES)
    except MemoryError:
        print(f"FAIL: bytearray({CLIP_BYTES}) MemoryError")
        return
    bitmap = displayio.Bitmap(W, H, 256)
    gc.collect()
    print(f"allocated clip buffer({CLIP_BYTES}) + bitmap, mem_free:", gc.mem_free())

    t0 = time.monotonic()
    status, _, length = net.get_into(pool, host, port, clip["url"], auth, buf)
    ms_dl = (time.monotonic() - t0) * 1000
    print(f"asset: {status} {length} bytes in {ms_dl:.0f} ms ({length * 8 / ms_dl:.0f} kbit/s)")
    if status != 200:
        return
    meta = net.parse_zclip(memoryview(buf)[:length])
    print(
        "clip:",
        f"{meta['width']}x{meta['height']}",
        f"frames={meta['frame_count']}",
        f"durations={meta['durations']}",
        f"total={meta['duration_ms']}ms",
    )

    def write_frame(offset, bitmap=bitmap, buf=buf, w=W, h=H):
        i = offset
        for y in range(h):
            for x in range(w):
                bitmap[x, y] = buf[i]
                i += 1

    offset = meta["data_offset"]
    t0 = time.monotonic()
    for _ in range(FRAMES):
        write_frame(offset)
    ms_frame = (time.monotonic() - t0) * 1000 / FRAMES
    pixels = W * H
    per_pixel = ms_frame * 1000 / pixels
    print(f"blit: {ms_frame:.1f} ms/frame ({1000 / ms_frame:.1f} fps), {per_pixel:.2f} us/pixel")
    print(f"2048-pixel frame: {per_pixel * 2048 / 1000:.1f} ms")
    print(f"blit gate >= {GATE_FPS} fps:", "PASS" if 1000 / ms_frame >= GATE_FPS else "FAIL")
    print("mem_free end:", gc.mem_free(), "| done")


main()

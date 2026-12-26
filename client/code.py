"""LED matrix client: polls a manifest, plays the server-rendered .zclip.

Builtins only (no Adafruit libs). Copy to CIRCUITPY/code.py with net.py and
palette.py beside it, and settings.toml configured.
"""

import gc
import json
import os
import time

import board
import displayio
import framebufferio
import microcontroller
import rgbmatrix
import socketpool
import wifi

import net
from palette import PALETTE

# One panel's pixels; the wall is PANELS_ACROSS x PANELS_DOWN of them.
PANEL_WIDTH = int(os.getenv("PANEL_WIDTH", 64))
PANEL_HEIGHT = int(os.getenv("PANEL_HEIGHT", 32))
PANELS_ACROSS = int(os.getenv("PANELS_ACROSS", 1))
PANELS_DOWN = int(os.getenv("PANELS_DOWN", 1))
# Per panel in chain order (panel 1 = the one with the controller plugged in):
# the 180 degree flip that undoes an upside-down mounting. Rendered server-side.
PANEL_ROTATIONS = os.getenv("PANEL_ROTATIONS", "")
ROTATION = int(os.getenv("ROTATION", 0))
MIRROR = 1 if str(os.getenv("MIRROR", "false")).lower() in ("true", "1") else 0
# Address lines a panel needs: rows are driven in two groups (R1/R2), so
# addresses = PANEL_HEIGHT // 2 -> log2 of that. 64x32 -> 4 (A-D), 64x64 -> 5.
ADDR_PINS = (PANEL_HEIGHT // 2).bit_length() - 1
W = PANEL_WIDTH * PANELS_ACROSS
H = PANEL_HEIGHT * PANELS_DOWN
MAX_CLIP_BYTES = int(os.getenv("MAX_CLIP_BYTES", 131072))
DEVICE_ID = os.getenv("DEVICE_ID", "panel")
SERVER_URL = os.getenv("SERVER_URL", "")
TOKEN = os.getenv("DEVICE_TOKEN", "")
SSID = os.getenv("CIRCUITPY_WIFI_SSID")
PASSWORD = os.getenv("CIRCUITPY_WIFI_PASSWORD")

RETRY_MIN_S = 1.0
RETRY_MAX_S = 30.0
BRIGHTNESS_STEPS = 32  # a 256-entry repalette costs ~6 ms on the board


def nvm_load_url():
    """Server URL saved in NVM by a remote switch, or None."""
    nvm = microcontroller.nvm
    if not nvm or len(nvm) < 6 or bytes(nvm[0:4]) != b"LPC1":
        return None
    end = 4
    while end < len(nvm) and nvm[end] != 0:
        end += 1
    return bytes(nvm[4:end]).decode() if end > 4 else None


def nvm_save_url(url):
    """Persist the server URL across reboots. False when NVM is unavailable."""
    nvm = microcontroller.nvm
    raw = url.encode()
    if not nvm or len(raw) + 5 > len(nvm):
        return False
    nvm[0:4] = b"LPC1"
    nvm[4 : 4 + len(raw)] = raw
    nvm[4 + len(raw)] = 0
    return True


def connect_wifi():
    while True:
        try:
            wifi.radio.connect(SSID, PASSWORD)
            print("wifi:", wifi.radio.ipv4_address)
            return
        except Exception as exc:
            print("wifi retry:", exc)
            time.sleep(5)


def make_display():
    matrix = rgbmatrix.RGBMatrix(
        width=W,
        height=H,
        bit_depth=3,
        rgb_pins=[
            board.MTX_R1, board.MTX_G1, board.MTX_B1,
            board.MTX_R2, board.MTX_G2, board.MTX_B2,
        ],
        addr_pins=board.MTX_ADDRESS[:ADDR_PINS],
        clock_pin=board.MTX_CLK,
        latch_pin=board.MTX_LAT,
        output_enable_pin=board.MTX_OE,
        tile=PANELS_DOWN,
        # Every panel orientation is applied server-side (SPEC.md 3), so the
        # driver must not flip anything itself.
        serpentine=False,
        doublebuffer=False,
    )
    display = framebufferio.FramebufferDisplay(matrix)
    palette = displayio.Palette(256)
    for i, color in enumerate(PALETTE):
        palette[i] = color
    bitmap = displayio.Bitmap(W, H, 256)
    group = displayio.Group()
    group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    display.root_group = group
    return display, bitmap, palette


def apply_level(palette, level):
    """Scale the whole palette: rgbmatrix's own brightness is on/off only, so
    a smooth dimmer (and a long wake-up fade) has to live in the palette."""
    scale = int(level * 255)
    for i in range(256):
        r, g, b = PALETTE[i]
        palette[i] = (r * scale // 255, g * scale // 255, b * scale // 255)


def write_frame(bitmap, buf, offset):
    i = offset
    for y in range(H):
        for x in range(W):
            bitmap[x, y] = buf[i]
            i += 1


def play_cycle(display, bitmap, buf, meta, tick):
    offset = meta["data_offset"]
    size = meta["frame_size"]
    due = time.monotonic()
    for index, duration in enumerate(meta["durations"]):
        tick()
        write_frame(bitmap, buf, offset + index * size)
        display.refresh()
        due += duration / 1000.0
        # Hold in small slices so a brightness fade advances during long frames.
        while True:
            tick()
            wait = due - time.monotonic()
            if wait <= 0:
                break
            time.sleep(wait if wait < 0.05 else 0.05)


def main():
    gc.collect()
    print("boot: mem_free", gc.mem_free())
    display, bitmap, palette = make_display()
    connect_wifi()
    pool = socketpool.SocketPool(wifi.radio)
    served_by = nvm_load_url() or SERVER_URL  # a remote switch outlives a reboot
    host, port = net.split_url(served_by)
    print("serving from", served_by)
    auth = {"Authorization": "Bearer " + TOKEN}
    path = (
        f"/api/v1/device/{DEVICE_ID}/manifest?width={W}&height={H}"
        f"&rotation={ROTATION}&mirror={MIRROR}&max_clip_bytes={MAX_CLIP_BYTES}"
    )
    if PANEL_ROTATIONS:
        path += (
            f"&panel_width={PANEL_WIDTH}&panel_height={PANEL_HEIGHT}"
            f"&panel_rotations={PANEL_ROTATIONS}"
        )

    buf = bytearray(MAX_CLIP_BYTES)
    state = {
        "clip": None,
        "hash": None,
        "etag": None,
        "meta": None,
        "poll_ms": 2000,
        "next_poll": 0.0,
        "backoff": 0.0,
        "level": 0.0,        # brightness actually applied to the palette
        "target": None,      # brightness the manifest asks for
        "fade_from": 0.0,
        "fade_start": 0.0,
        "fade_ms": 0,
        "step": 0,
        "fading": False,
        "url": served_by,
        "host": host,
        "port": port,
    }
    apply_level(palette, 0.0)  # boot dark; the first manifest fades up

    def tick():
        target = state["target"]
        if target is None:
            return
        fade_ms = state["fade_ms"]
        if fade_ms <= 0:
            level = target
        else:
            elapsed = (time.monotonic() - state["fade_start"]) * 1000.0
            if elapsed >= fade_ms:
                level = target
            else:
                level = state["fade_from"] + (target - state["fade_from"]) * elapsed / fade_ms
        step = int(level * BRIGHTNESS_STEPS + 0.5)
        if step == state["step"]:
            return
        if step < 0:
            step = 0
        elif step > BRIGHTNESS_STEPS:
            step = BRIGHTNESS_STEPS
        state["step"] = step
        state["level"] = step / BRIGHTNESS_STEPS
        apply_level(palette, state["level"])
        if state["fading"] and state["level"] == target:
            state["fading"] = False
            print("brightness settled at %.2f" % target)

    def poll_once():
        headers = auth
        if state["etag"]:
            headers = {"Authorization": auth["Authorization"], "If-None-Match": state["etag"]}
        status, resp_headers, body = net.get(pool, state["host"], state["port"], path, headers)
        state["next_poll"] = time.monotonic() + state["poll_ms"] / 1000.0
        if status == 304:
            return
        if status != 200:
            raise OSError("manifest %d" % status)
        manifest = json.loads(body)
        wanted = manifest.get("server_url")
        if wanted and wanted != state["url"]:
            # Remote move: the server we are talking to can hand us to another.
            state["url"] = wanted
            state["host"], state["port"] = net.split_url(wanted)
            state["etag"] = None        # re-read the manifest from the new server
            state["next_poll"] = 0.0    # ...straight away
            state["backoff"] = 0.0
            saved = nvm_save_url(wanted)
            # Keep playing the current clip until the new server answers.
            print("server ->", wanted, "(saved)" if saved else "(not saved: no NVM)")
            return
        state["etag"] = resp_headers.get("etag")
        state["poll_ms"] = int(manifest.get("poll_interval_ms", 2000))
        brightness = manifest.get("brightness")
        fade_ms = int(manifest.get("fade_ms", 0))
        if brightness is not None and (
            brightness != state["target"] or fade_ms != state["fade_ms"]
        ):
            state["fade_from"] = state["level"]
            state["fade_start"] = time.monotonic()
            state["fade_ms"] = fade_ms
            state["target"] = brightness
            state["fading"] = fade_ms > 0
            print("brightness %.2f over %d ms" % (brightness, fade_ms))
        clip = manifest.get("clip")
        if clip is None:
            state["clip"] = None
            state["hash"] = None
            state["meta"] = None
            print("manifest: no clip assigned")
            return
        if clip["hash"] == state["hash"]:
            return
        status, _, length = net.get_into(
            pool, state["host"], state["port"], clip["url"], auth, buf
        )
        if status != 200:
            raise OSError("asset %d" % status)
        meta = net.parse_zclip(memoryview(buf)[:length])
        if meta["width"] != W or meta["height"] != H:
            raise OSError("clip is %dx%d, panel is %dx%d" % (meta["width"], meta["height"], H, W))
        state["meta"] = meta
        state["clip"] = clip
        state["hash"] = clip["hash"]
        state["backoff"] = 0.0
        print(
            "clip %s: %d frames, %d ms, %d bytes"
            % (clip["hash"][:8], meta["frame_count"], meta["duration_ms"], length)
        )

    while True:
        now = time.monotonic()
        if now >= state["next_poll"] or state["clip"] is None:
            try:
                poll_once()
                state["backoff"] = 0.0
            except MemoryError:
                microcontroller.reset()
            except Exception as exc:
                print("poll failed:", exc)
                backoff = state["backoff"]
                backoff = RETRY_MIN_S if backoff <= 0 else min(RETRY_MAX_S, backoff * 2)
                state["backoff"] = backoff
                state["next_poll"] = time.monotonic() + backoff
                if not wifi.radio.connected:
                    connect_wifi()
            if state["clip"] is None:
                while time.monotonic() < state["next_poll"]:
                    tick()
                    time.sleep(0.05)
                continue
        try:
            play_cycle(display, bitmap, buf, state["meta"], tick)
        except MemoryError:
            microcontroller.reset()


main()

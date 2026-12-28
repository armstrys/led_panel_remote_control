"""LED matrix client: polls a manifest, plays the server-rendered .zclip.

Builtins only (no Adafruit libs). Copy to CIRCUITPY/code.py with net.py and
palette.py beside it, and settings.toml configured.
"""

import gc
import json
import os
import time

import board
import config as cfgmod
import displayio
import framebufferio
import microcontroller
import rgbmatrix
import select
import socketpool
import wifi

import net
from palette import PALETTE

# Values pushed to the board over HTTP (config.py) win over settings.toml and are
# kept in NVM so they survive a reboot. Geometry rides the same record: live
# keys (rotation/mirror/panel_rotations) apply on the next poll, sizes reset.
CONF = cfgmod.merge(cfgmod.defaults(os.getenv), cfgmod.load_nvm(microcontroller.nvm))
PANEL_WIDTH = int(CONF["panel_width"])
PANEL_HEIGHT = int(CONF["panel_height"])
PANELS_ACROSS = int(CONF["panels_across"])
PANELS_DOWN = int(CONF["panels_down"])
# Per panel in chain order (panel 1 = the one with the controller plugged in):
# clockwise correction 0/90/180/270 applied server-side.
PANEL_ROTATIONS = str(CONF.get("panel_rotations") or "")
ROTATION = int(CONF["rotation"])
MIRROR = 1 if CONF["mirror"] else 0
# Address lines a panel needs: rows are driven in two groups (R1/R2), so
# addresses = PANEL_HEIGHT // 2 -> log2 of that. 64x32 -> 4 (A-D), 64x64 -> 5.
ADDR_PINS = (PANEL_HEIGHT // 2).bit_length() - 1
W = PANEL_WIDTH * PANELS_ACROSS
H = PANEL_HEIGHT * PANELS_DOWN
MAX_CLIP_BYTES = int(CONF["max_clip_bytes"])
CONFIG_PORT = int(os.getenv("CONFIG_PORT", 8088))
# Bearer key a config push must present; unset means the endpoint accepts nothing.
CONFIG_KEY = os.getenv("CONFIG_KEY", "")
SSID = os.getenv("CIRCUITPY_WIFI_SSID")
PASSWORD = os.getenv("CIRCUITPY_WIFI_PASSWORD")

SERVER_URL = CONF["server_url"]
DEVICE_ID = CONF["device_id"]
TOKEN = CONF["device_token"]

RETRY_MIN_S = 1.0
RETRY_MAX_S = 30.0
BRIGHTNESS_STEPS = 32  # a 256-entry repalette costs ~6 ms on the board


def manifest_path(device_id=None, conf=None):
    c = conf or CONF
    device = device_id or c["device_id"]
    width = int(c["panel_width"]) * int(c["panels_across"])
    height = int(c["panel_height"]) * int(c["panels_down"])
    rotation = int(c["rotation"])
    mirror = 1 if c["mirror"] else 0
    budget = int(c["max_clip_bytes"])
    path = (
        f"/api/v1/device/{device}/manifest?width={width}&height={height}"
        f"&rotation={rotation}&mirror={mirror}&max_clip_bytes={budget}"
    )
    rotations = str(c.get("panel_rotations") or c.get("panel_mounting") or "")
    if rotations:
        pw = int(c["panel_width"])
        ph = int(c["panel_height"])
        path += f"&panel_width={pw}&panel_height={ph}&panel_rotations={rotations}"
    return path


def start_control(pool):
    """Listener for direct config pushes. None when it cannot be opened."""
    if not CONFIG_PORT:
        return None
    try:
        sock = pool.socket(pool.AF_INET, pool.SOCK_STREAM)
        sock.setsockopt(pool.SOL_SOCKET, pool.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", CONFIG_PORT))
        sock.listen(1)
        return sock
    except Exception as exc:
        print("config listener off:", exc)
        return None


def advertise_mdns():
    """Make the board reachable as <device-id>.local. Returns True on success."""
    try:
        import mdns

        server = mdns.Server(wifi.radio)
        server.hostname = DEVICE_ID
        server.advertise_service(service_type="_ledpanel", protocol="_tcp", port=CONFIG_PORT)
        return True
    except Exception as exc:
        print("mdns off:", exc)
        return False


def _reply(conn, status, payload):
    body = json.dumps(payload).encode()
    reason = "OK" if status == 200 else "Error"
    conn.send(
        ("HTTP/1.1 %d %s\r\nContent-Type: application/json\r\n"
         "Content-Length: %d\r\nConnection: close\r\n\r\n" % (status, reason, len(body))).encode()
        + body
    )


def handle_control(listener, state, conf, apply):
    """One config request: GET /config shows it, PUT /config changes it."""
    try:
        conn, _ = listener.accept()
    except OSError:
        return
    try:
        conn.settimeout(0.3)
        buf = bytearray(256)
        data = b""
        while b"\r\n\r\n" not in data:
            n = conn.recv_into(buf)
            if not n:
                break
            data += bytes(buf[:n])
            if len(data) > 2048:
                break
        if b"\r\n\r\n" not in data:
            return
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or 0)
        while len(body) < length:
            n = conn.recv_into(buf)
            if not n:
                break
            body += bytes(buf[:n])
        if not cfgmod.authorized(headers.get("authorization", ""), CONFIG_KEY):
            _reply(conn, 401, {"detail": "missing or wrong config key"})
            return
        if path.startswith("/config"):
            if method == "GET":
                _reply(conn, 200, {
                    "server_url": conf["server_url"],
                    "device_id": conf["device_id"],
                    "device_token_set": bool(conf["device_token"]),
                    "pushed": cfgmod.load_nvm(microcontroller.nvm) is not None,
                    "nvm_bytes": len(microcontroller.nvm) if microcontroller.nvm else 0,
                    "mdns": state.get("mdns", False),
                    "config_port": CONFIG_PORT if state.get("control") else 0,
                    "geometry": {
                        "width": int(conf["panel_width"]) * int(conf["panels_across"]),
                        "height": int(conf["panel_height"]) * int(conf["panels_down"]),
                        "rotation": int(conf["rotation"]),
                        "mirror": 1 if conf["mirror"] else 0,
                        "panel_width": int(conf["panel_width"]),
                        "panel_height": int(conf["panel_height"]),
                        "panels_across": int(conf["panels_across"]),
                        "panels_down": int(conf["panels_down"]),
                        "panel_rotations": str(conf.get("panel_rotations") or ""),
                        "max_clip_bytes": int(conf["max_clip_bytes"]),
                    },
                })
            elif method == "PUT":
                try:
                    payload = json.loads(body)
                except Exception as exc:
                    _reply(conn, 400, {"detail": str(exc)})
                    return
                if payload == {"clear": True}:
                    # drops the NVM record; settings.toml values apply at next boot
                    _reply(conn, 200, {"cleared": cfgmod.clear_nvm(microcontroller.nvm)})
                    return
                try:
                    patch = cfgmod.validate(payload)
                except Exception as exc:
                    _reply(conn, 400, {"detail": str(exc)})
                    return
                record = dict(cfgmod.load_nvm(microcontroller.nvm) or {})
                record.update(patch)
                saved = cfgmod.save_nvm(microcontroller.nvm, record)
                reset = cfgmod.needs_reset(patch)
                if not reset:
                    apply(patch)
                else:
                    state["reboot"] = True
                _reply(conn, 200, {"changed": sorted(patch.keys()),
                                   "saved": saved, "reboot": reset})
            else:
                _reply(conn, 405, {"detail": "use GET or PUT"})
        else:
            _reply(conn, 404, {"detail": "try /config"})
    except Exception as exc:
        print("control:", exc)
    finally:
        conn.close()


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
        "conf": dict(CONF),
    }
    state["host"], state["port"] = net.split_url(state["conf"]["server_url"])
    state["auth"] = {"Authorization": "Bearer " + state["conf"]["device_token"]}
    state["path"] = manifest_path(conf=state["conf"])
    apply_level(palette, 0.0)  # boot dark; the first manifest fades up

    def apply_config(patch):
        """A config push arrived: switch servers or geometry without a reboot."""
        conf = state["conf"]
        for key, value in patch.items():
            conf[key] = value
        state["host"], state["port"] = net.split_url(conf["server_url"])
        state["auth"] = {"Authorization": "Bearer " + conf["device_token"]}
        state["path"] = manifest_path(conf=conf)
        state["etag"] = None
        state["next_poll"] = 0.0
        state["backoff"] = 0.0
        print("config pushed:", sorted(patch.keys()), "-> server", conf["server_url"])

    listener = start_control(pool)
    poller = None
    if listener:
        state["mdns"] = advertise_mdns()
        poller = select.poll()
        poller.register(listener, select.POLLIN)
        print("config endpoint on port", CONFIG_PORT, "as", DEVICE_ID + ".local")
    state["control"] = bool(listener)

    def tick():
        if poller is not None and poller.poll(0):
            handle_control(listener, state, state["conf"], apply_config)
        if state.get("reboot"):
            print("geometry changed: resetting")
            microcontroller.reset()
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
        headers = state["auth"]
        if state["etag"]:
            headers = {
                "Authorization": state["auth"]["Authorization"],
                "If-None-Match": state["etag"],
            }
        status, resp_headers, body = net.get(
            pool, state["host"], state["port"], state["path"], headers
        )
        state["next_poll"] = time.monotonic() + state["poll_ms"] / 1000.0
        if status == 304:
            return
        if status != 200:
            raise OSError("manifest %d" % status)
        manifest = json.loads(body)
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
        migrate = manifest.get("migrate_url")
        if migrate and migrate != state["conf"]["server_url"]:
            # The current server asked us to move: trust it (it already picks
            # what we show), keep the identity, save it so a reboot stays moved.
            record = {k: state["conf"][k] for k in cfgmod.PUSHABLE}
            record["server_url"] = migrate
            saved = cfgmod.save_nvm(microcontroller.nvm, record)
            print("migrating to", migrate, "(saved to NVM)" if saved else "(no NVM)")
            apply_config({"server_url": migrate})
            return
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
            pool, state["host"], state["port"], clip["url"], state["auth"], buf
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

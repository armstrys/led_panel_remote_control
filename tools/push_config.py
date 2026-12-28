"""Push configuration straight to a board on the LAN - no server involved.

    CONFIG_KEY=... tools/push_config.py --host <board-host>            # show current config
    CONFIG_KEY=... tools/push_config.py --host <board-host> \\
        --server-url http://ledbox.local:8080 --device-id scoreboard-1

The board runs a small config endpoint (port CONFIG_PORT, default 8088) and
advertises <device-id>.local over mDNS, so `--host scoreboard-1.local` usually
works without knowing its address. Values are kept in NVM, so a push survives a
reboot. Geometry is accepted too: rotation/mirror/panel_rotations apply on the
next manifest poll, while sizes and max_clip_bytes persist and reset the board
so the display buffer is rebuilt from the merged config.

Every request must carry the board's CONFIG_KEY (`--key` or the CONFIG_KEY env
var). A board with no CONFIG_KEY in settings.toml refuses every push.

Stdlib only: runs anywhere Python does.
"""

import argparse
import json
import os
import urllib.error
import urllib.request


def call(host, port, method, payload=None, key=""):
    url = f"http://{host}:{port}/config"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return {"error": exc.code, **json.loads(exc.read() or b"{}")}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"error": str(exc)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, help="board hostname or address")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--show", action="store_true", help="just read the config")
    parser.add_argument("--server-url")
    parser.add_argument("--device-id")
    parser.add_argument("--device-token")
    parser.add_argument("--panel-width", type=int)
    parser.add_argument("--panel-height", type=int)
    parser.add_argument("--panels-across", type=int)
    parser.add_argument("--panels-down", type=int)
    parser.add_argument("--panel-rotations",
                        help='per-panel correction in chain order, e.g. "270,90"')
    parser.add_argument("--rotation", type=int, choices=(0, 90, 180, 270))
    parser.add_argument("--mirror", choices=("true", "false"))
    parser.add_argument("--max-clip-bytes", type=int)
    parser.add_argument("--key", default=os.environ.get("CONFIG_KEY", ""),
                        help="the board's CONFIG_KEY (default: $CONFIG_KEY)")
    parser.add_argument("--clear", action="store_true",
                        help="drop the NVM push record; settings.toml wins again at next boot")
    args = parser.parse_args()

    if not args.key:
        raise SystemExit("set --key or CONFIG_KEY: the board rejects pushes without it")

    if args.clear:
        print(json.dumps(call(args.host, args.port, "PUT", {"clear": True}, key=args.key), indent=2))
        return

    geometry = {
        "panel_width": args.panel_width,
        "panel_height": args.panel_height,
        "panels_across": args.panels_across,
        "panels_down": args.panels_down,
        "panel_rotations": args.panel_rotations,
        "rotation": args.rotation,
        "mirror": None if args.mirror is None else args.mirror == "true",
        "max_clip_bytes": args.max_clip_bytes,
    }
    if args.show or not any(
        (args.server_url, args.device_id, args.device_token)
    ) and all(v is None for v in geometry.values()):
        print(json.dumps(call(args.host, args.port, "GET", key=args.key), indent=2))
        return

    patch = {}
    if args.server_url:
        patch["server_url"] = args.server_url
    if args.device_id:
        patch["device_id"] = args.device_id
    if args.device_token:
        patch["device_token"] = args.device_token
    for key, value in geometry.items():
        if value is not None:
            patch[key] = value
    result = call(args.host, args.port, "PUT", patch, key=args.key)
    print(json.dumps(result, indent=2))
    if result.get("reboot"):
        print("\nboard accepted the geometry and is resetting; read it again once it reconnects")
        return
    if "error" not in result:
        print("\nnow serving:", json.dumps(call(args.host, args.port, "GET", key=args.key), indent=2))


if __name__ == "__main__":
    main()

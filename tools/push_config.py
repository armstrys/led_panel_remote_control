"""Push configuration straight to a board on the LAN - no server involved.

    tools/push_config.py --host <board-host>                     # show current config
    tools/push_config.py --host <board-host> \\
        --server-url http://ledbox.local:8080 --device-id scoreboard-1

The board runs a small config endpoint (port CONFIG_PORT, default 8088) and
advertises <device-id>.local over mDNS, so `--host scoreboard-1.local` usually
works without knowing its address. Values are kept in NVM, so a push survives a
reboot; geometry (panel size, rotations) still comes from settings.toml.

Stdlib only: runs anywhere Python does.
"""

import argparse
import json
import urllib.error
import urllib.request


def call(host, port, method, payload=None):
    url = f"http://{host}:{port}/config"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return {"error": exc.code, **json.loads(exc.read() or b"{}")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, help="board hostname or address")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--show", action="store_true", help="just read the config")
    parser.add_argument("--server-url")
    parser.add_argument("--device-id")
    parser.add_argument("--device-token")
    args = parser.parse_args()

    if args.show or not any((args.server_url, args.device_id, args.device_token)):
        print(json.dumps(call(args.host, args.port, "GET"), indent=2))
        return

    patch = {}
    if args.server_url:
        patch["server_url"] = args.server_url
    if args.device_id:
        patch["device_id"] = args.device_id
    if args.device_token:
        patch["device_token"] = args.device_token
    result = call(args.host, args.port, "PUT", patch)
    print(json.dumps(result, indent=2))
    if "error" not in result:
        print("\nnow serving:", json.dumps(call(args.host, args.port, "GET"), indent=2))


if __name__ == "__main__":
    main()

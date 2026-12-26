"""Drive client/net.py (the zero-lib CircuitPython transport) over a real socket."""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

SERVER_DIR = Path(__file__).resolve().parents[1]
CLIENT_DIR = SERVER_DIR.parent / "client"


class PoolShim:
    """Looks enough like socketpool.SocketPool for client/net.py."""

    AF_INET = socket.AF_INET
    SOCK_STREAM = socket.SOCK_STREAM

    @staticmethod
    def socket(family, type_):
        return socket.socket(family, type_)

    @staticmethod
    def getaddrinfo(host, port):
        return socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)


def load_net():
    spec = importlib.util.spec_from_file_location("client_net", CLIENT_DIR / "net.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def free_port():
    with socket.socket() as sock:
        sock.bind(("localhost", 0))
        return sock.getsockname()[1]


@pytest.fixture
def live_server(tmp_path):
    port = free_port()
    env = {
        **os.environ,
        "DATA_DIR": str(tmp_path),
        "PUBLISH_TOKEN": "pub-token",
        "DEVICE_TOKEN": "dev-token",
    }
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
            "--host", "localhost", "--port", str(port),
        ],
        cwd=SERVER_DIR,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://localhost:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/healthz", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        proc.terminate()
        raise RuntimeError("server did not start")
    try:
        yield base, port
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_bare_client_transport_against_live_server(live_server):
    import io
    import zipfile

    import numpy as np
    from PIL import Image

    net = load_net()
    base, port = live_server
    pub = {"Authorization": "Bearer pub-token"}
    dev = {"Authorization": "Bearer dev-token"}

    # Two-frame content so duration parsing is exercised.
    frames = []
    for i, marks in enumerate([[(0, 0)], [(63, 31)]]):
        arr = np.zeros((32, 64, 3), dtype=np.uint8)
        for x, y in marks:
            arr[y, x] = (255, 255, 255)
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="PNG")
        frames.append(buf.getvalue())
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        for i, data in enumerate(frames):
            zf.writestr(f"frame_{i:02d}.png", data)

    content_id = httpx.post(
        base + "/api/v1/content",
        headers=pub,
        files={"file": ("anim.zip", zbuf.getvalue())},
    ).json()["id"]
    httpx.put(
        base + "/api/v1/playlists/scores",
        headers=pub,
        json={"items": [{"content_id": content_id, "duration_ms": 900}]},
    ).raise_for_status()
    httpx.put(
        base + "/api/v1/assign/device:probe",
        headers=pub,
        json={"playlist": "scores"},
    ).raise_for_status()

    path = "/api/v1/device/probe/manifest?width=64&height=32&rotation=0&mirror=0&max_clip_bytes=131072"
    status, headers, body = net.get(PoolShim, "localhost", port, path, dev)
    assert status == 200, body
    manifest = json.loads(body)
    clip = manifest["clip"]
    assert clip["frame_count"] == 2 and clip["duration_ms"] == 900
    assert headers["etag"] == f'"{manifest["version"]}"'

    buf = bytearray(131072)
    status, _, length = net.get_into(PoolShim, "localhost", port, clip["url"], dev, buf)
    assert status == 200
    assert length == 8 + 4 * 2 + 2 * 64 * 32
    meta = net.parse_zclip(memoryview(buf)[:length])
    assert (meta["width"], meta["height"], meta["frame_count"]) == (64, 32, 2)
    assert meta["durations"] == [450, 450]
    assert meta["data_offset"] == 16
    assert buf[meta["data_offset"]] == 255  # white marker at (0,0)
    second = meta["data_offset"] + meta["frame_size"] + 64 * 31 + 63
    assert buf[second] == 255  # white marker at (63,31) of frame two

    # ETag replay -> 304 with an empty body.
    status, _, body = net.get(
        PoolShim, "localhost", port, path, {**dev, "If-None-Match": headers["etag"]}
    )
    assert status == 304 and body == b""

    # Auth failures come back as a parseable detail string.
    status, _, body = net.get(PoolShim, "localhost", port, path, {"Authorization": "Bearer nope"})
    assert status == 403 and "detail" in json.loads(body)

    # A buffer that cannot hold the clip fails loudly instead of overrunning.
    with pytest.raises(OSError, match="exceeds buffer"):
        net.get_into(PoolShim, "localhost", port, clip["url"], dev, bytearray(512))

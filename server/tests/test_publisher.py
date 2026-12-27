"""Tests for tools/publisher.py against a real (in-process) server.

One case per way the helper can leak or fight: an unchanged frame must cost
nothing, a changed frame must not leave the old content row behind, the
registry must survive a restart without growing forever, and the manifest
query must come from the device's own registered profile.
"""

import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from publisher import Publisher

PUB = {"Authorization": "Bearer pub-token"}
GEOM = {"width": 64, "height": 32, "rotation": 0, "mirror": 0}
DEV_ID = "wall-1"


def solid(color):
    return Image.new("RGB", (64, 32), color)


def _png(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def pub(client):
    client.get(f"/api/v1/device/{DEV_ID}/manifest", params=GEOM, headers=PUB)
    return Publisher(
        "http://testserver", "pub-token", registry_path=False, client=client
    )


def test_show_uploads_once_then_costs_nothing(pub, client):
    r1 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=3000)
    assert r1.uploaded and r1.changed

    # same bytes, same hold, already assigned: a dict lookup, no write
    r2 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=3000)
    assert r2.content_id == r1.content_id and not r2.uploaded and not r2.changed

    # a new hold rewrites the playlist but must not re-upload the image
    r3 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=9000)
    assert r3.content_id == r1.content_id and not r3.uploaded and r3.changed
    playlists = {
        p["name"]: p for p in client.get("/api/v1/playlists", headers=PUB).json()
    }
    assert playlists["scores"]["items"][0]["duration_ms"] == 9000

    assert len(client.get("/api/v1/content", headers=PUB).json()) == 1


def test_show_replaces_the_old_content_and_retakes_the_device(pub, client):
    pub.show(solid((255, 0, 0)), "scores", DEV_ID)
    r = pub.show(solid((0, 0, 255)), "scores", DEV_ID)
    assert r.uploaded and r.changed
    content = {c["id"] for c in client.get("/api/v1/content", headers=PUB).json()}
    assert content == {r.content_id}, "the replaced image must not be left behind"

    # another publisher took the device: re-assign without re-uploading
    other = client.post(
        "/api/v1/content",
        headers=PUB,
        files={"file": ("other.png", _png(solid((0, 255, 0))), "image/png")},
    ).json()["id"]
    client.put(
        "/api/v1/playlists/other",
        headers=PUB,
        json={"items": [{"content_id": other, "duration_ms": 5000}]},
    )
    client.put(
        f"/api/v1/assign/device:{DEV_ID}", headers=PUB, json={"playlist": "other"}
    )
    r2 = pub.show(solid((0, 0, 255)), "scores", DEV_ID)
    assert r2.changed and not r2.uploaded
    assert pub.device(DEV_ID)["assignment"] == "scores"


def test_registry_survives_a_restart_and_does_not_grow(client, tmp_path):
    client.get(f"/api/v1/device/{DEV_ID}/manifest", params=GEOM, headers=PUB)
    reg = tmp_path / "reg.json"
    pub = Publisher("http://testserver", "pub-token", registry_path=reg, client=client)
    r1 = pub.show(solid((255, 0, 0)), "scores", DEV_ID)
    assert json.loads(reg.read_text())

    # a restarted service reads its ids back: same id, no upload
    pub2 = Publisher("http://testserver", "pub-token", registry_path=reg, client=client)
    r2 = pub2.show(solid((255, 0, 0)), "scores", DEV_ID)
    assert r2.content_id == r1.content_id and not r2.uploaded and not r2.changed

    # replacing the frame drops the dead id from the registry as well, so a
    # loop that renders new bytes every tick does not grow the file forever
    for i in range(5):
        pub2.show(solid((0, 40 * i + 1, 0)), "scores", DEV_ID)
    assert len(json.loads(reg.read_text())) == 1


def test_manifest_uses_the_registered_profile_and_rejects_unknown(pub, client):
    client.get(
        f"/api/v1/device/{DEV_ID}/manifest",
        params={
            **GEOM,
            "width": 64,
            "height": 64,
            "panel_width": 64,
            "panel_height": 32,
            "panel_rotations": "180,0",
        },
        headers=PUB,
    )
    pub.show(solid((255, 0, 0)), "scores", DEV_ID)
    m = pub.manifest(DEV_ID)
    assert m["clip"]["frame_count"] == 1 and m["truncated"] is False

    with pytest.raises(LookupError):
        pub.manifest("never-seen")

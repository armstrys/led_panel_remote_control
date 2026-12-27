"""Tests for tools/publisher.py against a real (in-process) server."""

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
    import io

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def pub(client):
    client.get(f"/api/v1/device/{DEV_ID}/manifest", params=GEOM, headers=PUB)
    return Publisher(
        "http://testserver", "pub-token", registry_path=False, client=client
    )


def test_show_uploads_once_and_reuses_identical_bytes(pub, client):
    r1 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=3000)
    assert r1.uploaded and r1.changed

    r2 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=3000)
    assert r2.content_id == r1.content_id
    assert not r2.uploaded
    assert not r2.changed  # nothing written: same content, same hold, already assigned

    content = client.get("/api/v1/content", headers=PUB).json()
    assert len(content) == 1


def test_show_writes_when_the_image_changes(pub, client):
    pub.show(solid((255, 0, 0)), "scores", DEV_ID)
    r = pub.show(solid((0, 0, 255)), "scores", DEV_ID)
    assert r.uploaded and r.changed
    content = {c["id"] for c in client.get("/api/v1/content", headers=PUB).json()}
    assert len(content) == 1, "the replaced image must not be left behind"
    assert r.content_id in content


def test_show_reassigns_when_another_publisher_took_the_device(pub, client):
    pub.show(solid((255, 0, 0)), "scores", DEV_ID)
    # a second publisher takes the device: give it its own content + playlist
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
    r = pub.show(solid((255, 0, 0)), "scores", DEV_ID)
    assert r.changed and not r.uploaded
    assert pub.device(DEV_ID)["assignment"] == "scores"


def test_show_changes_hold_without_reuploading(pub, client):
    r1 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=3000)
    r2 = pub.show(solid((255, 0, 0)), "scores", DEV_ID, hold_ms=9000)
    assert r2.content_id == r1.content_id and not r2.uploaded and r2.changed
    playlists = {
        p["name"]: p for p in client.get("/api/v1/playlists", headers=PUB).json()
    }
    assert playlists["scores"]["items"][0]["duration_ms"] == 9000


def test_manifest_uses_the_devices_registered_profile(pub, client):
    client.get(
        f"/api/v1/device/{DEV_ID}/manifest",
        params={
            "width": 64,
            "height": 64,
            "rotation": 0,
            "mirror": 0,
            "panel_width": 64,
            "panel_height": 32,
            "panel_rotations": "180,0",
        },
        headers=PUB,
    )
    dev_id = "wall-2"
    client.get(
        f"/api/v1/device/{dev_id}/manifest",
        params={
            "width": 64,
            "height": 64,
            "rotation": 0,
            "mirror": 0,
            "panel_width": 64,
            "panel_height": 32,
            "panel_rotations": "180,0",
        },
        headers=PUB,
    )
    pub.show(solid((255, 0, 0)), "scores", dev_id)
    m = pub.manifest(dev_id)
    assert m["clip"]["frame_count"] == 1
    assert m["truncated"] is False


def test_unknown_device_is_a_lookup_error(pub):
    with pytest.raises(LookupError):
        pub.manifest("never-seen")

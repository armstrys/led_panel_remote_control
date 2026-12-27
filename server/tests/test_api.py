import io
import zipfile

from app import zclip
from conftest import DEV, PUB, png, rgb, upload

GEOM = {"width": 64, "height": 32, "rotation": 0, "mirror": 0}
MANIFEST = "/api/v1/device/scoreboard-1/manifest"


def make_zip(names: list[str], frames: list[bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in zip(names, frames):
            zf.writestr(name, data)
    return buf.getvalue()


def test_auth_is_required_and_scoped(client):
    assert client.get(MANIFEST, params=GEOM).status_code == 401
    assert client.post("/api/v1/content", files={"file": ("a.png", b"x")}).status_code == 401
    assert client.get(MANIFEST, params=GEOM, headers=PUB).status_code == 200
    assert upload(client, png(rgb(64, 32))).status_code == 201
    assert (
        client.put("/api/v1/playlists/p", json={"items": []}, headers=DEV).status_code == 403
    )
    assert client.get("/api/v1/devices", headers=DEV).status_code == 403


def test_publish_to_manifest_to_asset_round_trip(client):
    assert upload(client, png(rgb(64, 32, marks=[(0, 0)]))).status_code == 201
    content_id = client.get("/api/v1/content", headers=PUB).json()[0]["id"]
    assert client.put(
        f"/api/v1/playlists/scores", json={"items": [{"content_id": content_id}]}, headers=PUB
    ).status_code == 200
    assert client.put("/api/v1/assign/default", json={"playlist": "scores"}, headers=PUB).status_code == 200

    manifest = client.get(MANIFEST, params=GEOM, headers=DEV).json()
    clip = manifest["clip"]
    assert clip["frame_count"] == 1 and clip["duration_ms"] == 1000
    assert manifest["truncated"] is False
    assert manifest["brightness"] == 1.0

    asset = client.get(clip["url"], headers=DEV)
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "immutable"
    parsed = zclip.unpack(asset.content)
    assert parsed["frames"][0][0] == 255  # white marker at (0,0), rotation 0
    assert len(asset.content) == 8 + 4 + 2048


def test_etag_304_and_manifest_version_moves_on_change(client):
    client.post("/api/v1/content", headers=PUB, files={"file": ("a.png", png(rgb(64, 32, marks=[(0, 0)])))})
    content_id = client.get("/api/v1/content", headers=PUB).json()[0]["id"]
    client.put("/api/v1/playlists/scores", json={"items": [{"content_id": content_id}]}, headers=PUB)
    client.put("/api/v1/assign/default", json={"playlist": "scores"}, headers=PUB)

    first = client.get(MANIFEST, params=GEOM, headers=DEV)
    etag = first.headers["etag"]
    assert etag == f'"{first.json()["version"]}"'
    assert client.get(MANIFEST, params=GEOM, headers={**DEV, "If-None-Match": etag}).status_code == 304
    assert client.get(MANIFEST, params=GEOM, headers={**DEV, "If-None-Match": etag.strip('"')}).status_code == 304

    # brightness-only change must move the version
    assert client.put("/api/v1/assign/default", json={"brightness": 0.5}, headers=PUB).json()["playlist"] == "scores"
    second = client.get(MANIFEST, params=GEOM, headers={**DEV, "If-None-Match": etag})
    assert second.status_code == 200
    assert second.json()["brightness"] == 0.5
    assert second.headers["etag"] != etag

    # geometry change must move the version
    rotated = client.get(MANIFEST, params={**GEOM, "rotation": 90}, headers=DEV).json()
    assert rotated["version"] != second.json()["version"]


def test_brightness_fade_is_per_device_and_moves_the_etag(client):
    content_id = upload(client, png(rgb(64, 32, marks=[(0, 0)]))).json()["id"]
    client.put("/api/v1/playlists/scores", json={"items": [{"content_id": content_id}]}, headers=PUB)
    client.put("/api/v1/assign/device:wall-b", json={"playlist": "scores"}, headers=PUB)
    manifest_url = MANIFEST.replace("scoreboard-1", "wall-b")
    first = client.get(manifest_url, params=GEOM, headers=DEV).json()
    assert (first["brightness"], first["fade_ms"]) == (1.0, 0)

    put = client.put(
        "/api/v1/assign/device:wall-b",
        json={"brightness": 0.4, "fade_ms": 30000},
        headers=PUB,
    )
    assert put.json()["fade_ms"] == 30000
    second = client.get(manifest_url, params=GEOM, headers=DEV).json()
    assert (second["brightness"], second["fade_ms"]) == (0.4, 30000)
    assert second["version"] != first["version"]

    # partial update: brightness alone must not reset the fade
    client.put("/api/v1/assign/device:wall-b", json={"brightness": 0.9}, headers=PUB)
    third = client.get(manifest_url, params=GEOM, headers=DEV).json()
    assert (third["brightness"], third["fade_ms"]) == (0.9, 30000)

    bad = client.put("/api/v1/assign/device:wall-b", json={"fade_ms": -1}, headers=PUB)
    assert bad.status_code == 422


def test_poll_interval_is_per_device_and_defaults_to_the_server_setting(client):
    client.get(MANIFEST, params=GEOM, headers=DEV)
    other = MANIFEST.replace("scoreboard-1", "wall-b")
    assert client.get(MANIFEST, params=GEOM, headers=DEV).json()["poll_interval_ms"] == 2000
    assert client.get(other, params=GEOM, headers=DEV).json()["poll_interval_ms"] == 2000

    # a slow wall polls rarely, the other keeps the default
    client.put(
        "/api/v1/assign/device:wall-b", json={"poll_interval_ms": 600000}, headers=PUB
    )
    assert client.get(other, params=GEOM, headers=DEV).json()["poll_interval_ms"] == 600000
    assert client.get(MANIFEST, params=GEOM, headers=DEV).json()["poll_interval_ms"] == 2000

    # partial update: a playlist change must not reset the cadence
    client.put("/api/v1/assign/device:wall-b", json={"brightness": 0.3}, headers=PUB)
    body = client.get(other, params=GEOM, headers=DEV).json()
    assert (body["brightness"], body["poll_interval_ms"]) == (0.3, 600000)

    # the floor keeps a board with no clip from polling in a tight loop
    assert client.put(
        "/api/v1/assign/device:wall-b", json={"poll_interval_ms": 0}, headers=PUB
    ).status_code == 422


def test_a_slow_polling_wall_is_not_reported_offline(client, settings):
    import sqlite3
    from datetime import datetime, timedelta, timezone

    client.put("/api/v1/assign/device:wall-b", json={"poll_interval_ms": 600000}, headers=PUB)
    client.get(MANIFEST, params=GEOM, headers=DEV)  # the ordinary 2 s wall
    client.get(MANIFEST.replace("scoreboard-1", "wall-b"), params=GEOM, headers=DEV)
    two_min_ago = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat(
        timespec="seconds"
    )
    con = sqlite3.connect(settings.db_path)
    con.execute("UPDATE devices SET last_seen='2026-01-01T00:00:00+00:00'")
    con.execute("UPDATE devices SET last_seen=? WHERE id='wall-b'", (two_min_ago,))
    con.commit()
    con.close()
    # 2 min quiet: past the 60 s window, inside 2x the 10 min poll interval
    slow = client.get("/api/v1/device/wall-b/preview").json()
    assert slow["poll_interval_ms"] == 600000 and slow["online"] is True
    assert slow["age_s"] > 60
    assert client.get("/api/v1/device/scoreboard-1/preview").json()["online"] is False


def test_multiple_publish_keys_and_device_allow_list(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        data_dir=tmp_path,
        device_token="dev-token",
        publish_token="house-key",
        publish_tokens=("agent-key", "laptop-key"),
        allowed_devices=("probe",),
    )
    client = TestClient(create_app(settings))

    # every publish key works; the device key still cannot publish
    for key in ("house-key", "agent-key", "laptop-key"):
        r = client.get("/api/v1/devices", headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 200, key
    assert client.post(
        "/api/v1/content",
        headers={"Authorization": "Bearer dev-token"},
        files={"file": ("a.png", png(rgb(64, 32)))},
    ).status_code == 403
    assert client.get(
        "/api/v1/devices", headers={"Authorization": "Bearer not-a-key"}
    ).status_code == 403

    # only listed device ids may poll, and rejects are not registered
    ok = client.get(MANIFEST.replace("scoreboard-1", "probe"), params=GEOM, headers=DEV)
    blocked = client.get(MANIFEST.replace("scoreboard-1", "rogue"), params=GEOM, headers=DEV)
    assert ok.status_code == 200
    assert blocked.status_code == 403 and "ALLOWED_DEVICES" in blocked.json()["detail"]
    house = {"Authorization": "Bearer house-key"}
    ids = [d["id"] for d in client.get("/api/v1/devices", headers=house).json()]
    assert ids == ["probe"]

    # an empty allow list means "any device", as before
    open_settings = Settings(
        data_dir=tmp_path / "open", device_token="dev-token", publish_token="house-key"
    )
    open_client = TestClient(create_app(open_settings))
    assert open_client.get(MANIFEST.replace("scoreboard-1", "anything"), params=GEOM, headers=DEV).status_code == 200


def test_devices_expose_the_profile_needed_to_verify_a_manifest(client):
    wall = {"width": 64, "height": 64, "rotation": 0, "mirror": 0,
            "panel_width": 64, "panel_height": 32, "panel_rotations": "180,0"}
    assert client.get(MANIFEST, params=wall, headers=DEV).status_code == 200
    device = client.get("/api/v1/devices", headers=PUB).json()[0]
    assert (device["width"], device["height"], device["panel_width"],
            device["panel_height"], device["panel_rotations"]) == (64, 64, 64, 32, "180,0")


def test_bare_manifest_poll_does_not_wipe_the_panel_profile(client):
    wall = {"width": 64, "height": 64, "rotation": 0, "mirror": 0,
            "panel_width": 64, "panel_height": 32, "panel_rotations": "180,0"}
    assert client.get(MANIFEST, params=wall, headers=DEV).status_code == 200
    # a tool probing with only width/height must leave the profile intact
    assert client.get(MANIFEST, params={"width": 64, "height": 64}, headers=DEV).status_code == 200
    device = client.get("/api/v1/devices", headers=PUB).json()[0]
    assert (device["panel_width"], device["panel_height"], device["panel_rotations"]) == (64, 32, "180,0")


def test_no_assignment_means_null_clip(client):
    body = client.get(MANIFEST, params=GEOM, headers=DEV).json()
    assert body["clip"] is None and body["truncated"] is False


def test_truncate_to_fit_and_observe_device_profile(client):
    frames = [png(rgb(8, 8, color=(i * 5, 0, 0))) for i in range(40)]
    data = make_zip([f"frame_{i:03d}.png" for i in range(40)], frames)
    assert upload(client, data, filename="anim.zip").status_code == 201
    content_id = client.get("/api/v1/content", headers=PUB).json()[0]["id"]
    assert client.get(f"/api/v1/content/{content_id}", headers=PUB).json()["frame_count"] == 40
    client.put("/api/v1/playlists/scores", json={"items": [{"content_id": content_id}]}, headers=PUB)
    client.put("/api/v1/assign/device:wall-a", json={"playlist": "scores"}, headers=PUB)

    budget = 8 + 10 * (4 + 64 * 32)  # exactly 10 frames at 64x32
    roomy = client.get(
        MANIFEST.replace("scoreboard-1", "wall-a"),
        params={**GEOM, "max_clip_bytes": budget},
        headers=DEV,
    ).json()
    assert roomy["clip"]["frame_count"] == 10 and roomy["truncated"] is True

    tiny = client.get(
        MANIFEST.replace("scoreboard-1", "wall-a"),
        params={**GEOM, "max_clip_bytes": 12},
        headers=DEV,
    ).json()
    assert tiny["clip"] is None and tiny["truncated"] is True

    devices = client.get("/api/v1/devices", headers=PUB).json()
    assert {"id": "wall-a", "assignment": "scores"}.items() <= devices[0].items()


def test_zip_naming_rules_and_gif_timing(client):
    mixed = make_zip(["frame_9.png", "frame_10.png"], [png(rgb(8, 8)), png(rgb(8, 8))])
    assert upload(client, mixed, filename="anim.zip").status_code == 400
    unpadded = make_zip(["frame1.png", "frame2.png"], [png(rgb(8, 8)), png(rgb(8, 8))])
    assert upload(client, unpadded, filename="anim.zip").status_code == 400
    padded = make_zip(["frame_01.png", "frame_00.png"], [png(rgb(8, 8)), png(rgb(8, 8))])
    assert upload(client, padded, filename="anim.zip").status_code == 201

    gif = io.BytesIO()
    from PIL import Image

    imgs = [Image.fromarray(rgb(8, 8, color=(255, 0, 0))), Image.fromarray(rgb(8, 8, color=(0, 255, 0)))]
    imgs[0].save(gif, format="GIF", save_all=True, append_images=imgs[1:], duration=10, loop=0)
    assert upload(client, gif.getvalue(), filename="blink.gif").status_code == 201
    bodies = client.get("/api/v1/content", headers=PUB).json()
    anim = next(b for b in bodies if b["name"] == "blink.gif")
    detail = client.get(f"/api/v1/content/{anim['id']}", headers=PUB).json()
    assert detail["frame_count"] == 2
    assert detail["base_durations_ms"] == [20, 20]  # 10ms GIF delay clamped to 20ms


def test_delete_content_respects_playlists(client):
    content_id = upload(client, png(rgb(64, 32))).json()["id"]
    client.put("/api/v1/playlists/scores", json={"items": [{"content_id": content_id}]}, headers=PUB)
    blocked = client.delete(f"/api/v1/content/{content_id}", headers=PUB)
    assert blocked.status_code == 409 and "scores" in blocked.json()["detail"]
    assert client.delete(f"/api/v1/content/{content_id}?force=true", headers=PUB).status_code == 200
    client.put("/api/v1/assign/default", json={"playlist": "scores"}, headers=PUB)
    assert client.get(MANIFEST, params=GEOM, headers=DEV).json()["clip"] is None


def test_error_bodies_are_strings(client):
    assert client.put("/api/v1/playlists/p", json={"items": []}, headers=PUB).json()["detail"]
    assert isinstance(client.put("/api/v1/playlists/p", json={"items": []}, headers=PUB).json()["detail"], str)
    missing = client.put("/api/v1/playlists/p", json={"items": [{"content_id": "nope"}]}, headers=PUB)
    assert missing.status_code == 400 and "nope" in missing.json()["detail"]
    bad_target = client.put("/api/v1/assign/tag:wall", json={"playlist": "scores"}, headers=PUB)
    assert bad_target.status_code == 400
    bad_geom = client.get(MANIFEST, params={**GEOM, "rotation": 45}, headers=DEV)
    assert bad_geom.status_code == 400
    bad_geom = client.get(MANIFEST, params={**GEOM, "width": 256}, headers=DEV)
    assert bad_geom.status_code == 422 and isinstance(bad_geom.json()["detail"], str)
    assert client.get("/api/v1/assets/nope.zclip", headers=DEV).status_code == 404

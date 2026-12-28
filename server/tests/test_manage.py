"""The manage page: a shell that holds nothing, plus the write routes it calls.

The page must be safe to serve unauthenticated — it is a form, not data — and
everything it does must go through the same publish-scoped API as curl.
"""

from conftest import DEV, PUB, png, rgb, upload

MANAGE = "/manage"


def test_manage_page_loads_reads_without_a_token(client):
    page = client.get(MANAGE)
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    # the page carries no credentials of its own: it asks for one and keeps it
    # in sessionStorage, never localStorage, and never in the URL
    assert "localStorage" not in page.text
    assert "sessionStorage" in page.text
    assert "publish token" in page.text
    assert 'type=password' in page.text
    # reads happen on load, with no token; the body is not hidden behind one
    assert "id=body hidden" not in page.text
    assert "load().catch(fail)" in page.text
    assert "/api/v1/preview/devices" in page.text
    assert "Resume automatic" in page.text
    assert "who wants the wall" in page.text.lower()
    # and no device or playlist name is baked into the markup
    assert "scoreboard" not in page.text


def test_manage_page_does_not_expose_write_routes_without_a_token(client):
    # read side is public: the page loads every list without a key
    cid = upload(client, png(rgb(64, 32))).json()["id"]
    client.put("/api/v1/playlists/p", json={"items": [{"content_id": cid}]}, headers=PUB)
    for path in (
        "/api/v1/content",
        "/api/v1/playlists",
        "/api/v1/assignments",
        "/api/v1/claims",
        f"/api/v1/content/{cid}/thumb.png",
        "/api/v1/preview/devices",
    ):
        assert client.get(path).status_code == 200, path
    # write side still needs a token
    for method, path in (
        ("get", "/api/v1/devices"),
    ):
        assert getattr(client, method)(path).status_code == 401, path
    assert client.delete("/api/v1/devices/x").status_code == 401
    assert client.delete("/api/v1/assign/default").status_code == 401
    assert client.put("/api/v1/playlists/x", json={"items": []}).status_code == 401
    assert client.delete(f"/api/v1/content/{cid}").status_code == 401
    assert client.put("/api/v1/claims/manual", json={"playlist": "p"}).status_code == 401


def test_public_read_routes_expose_inventory_only(client):
    cid = upload(client, png(rgb(64, 32))).json()["id"]
    client.put("/api/v1/playlists/p", json={"items": [{"content_id": cid}]}, headers=PUB)
    client.put("/api/v1/assign/default", json={"playlist": "p", "brightness": 0.5}, headers=PUB)
    content = client.get("/api/v1/content").json()[0]
    assert set(content) == {"id", "name", "frame_count", "created_at"}
    playlist = client.get("/api/v1/playlists").json()[0]
    assert set(playlist) == {"name", "items"}
    assignment = client.get("/api/v1/assignments").json()[0]
    assert set(assignment) == {
        "target", "playlist", "brightness", "fade_ms", "poll_interval_ms"
    }
    assert client.get("/api/v1/claims").json() == []


def test_assignments_can_be_listed_and_cleared(client):
    geom = {"width": 64, "height": 32, "rotation": 0, "mirror": 0}
    client.get("/api/v1/device/scoreboard-1/manifest", params=geom, headers=DEV)
    assert upload(client, png(rgb(64, 32))).status_code == 201
    cid = client.get("/api/v1/content", headers=PUB).json()[0]["id"]
    client.put("/api/v1/playlists/p", json={"items": [{"content_id": cid}]}, headers=PUB)
    client.put("/api/v1/assign/default", json={"playlist": "p", "brightness": 0.5}, headers=PUB)
    client.put("/api/v1/assign/device:scoreboard-1", json={"playlist": "p"}, headers=PUB)

    rows = client.get("/api/v1/assignments", headers=PUB).json()
    assert {r["target"] for r in rows} == {"default", "device:scoreboard-1"}
    default = next(r for r in rows if r["target"] == "default")
    assert default["playlist"] == "p" and default["brightness"] == 0.5

    assert client.delete("/api/v1/assign/device:scoreboard-1", headers=PUB).status_code == 200
    assert client.delete("/api/v1/assign/device:scoreboard-1", headers=PUB).status_code == 404
    # and the wall falls back to the default row, as before
    assert client.get("/api/v1/devices", headers=PUB).json()[0]["assignment"] == "p"


def test_deleting_a_device_takes_its_assignment_with_it(client):
    geom = {"width": 64, "height": 32, "rotation": 0, "mirror": 0}
    client.get("/api/v1/device/scoreboard-1/manifest", params=geom, headers=DEV)
    client.put("/api/v1/assign/default", json={"playlist": None}, headers=PUB)
    assert client.get("/api/v1/devices", headers=PUB).json()[0]["id"] == "scoreboard-1"

    assert client.delete("/api/v1/devices/scoreboard-1", headers=PUB).status_code == 200
    assert client.get("/api/v1/devices", headers=PUB).json() == []
    # the device's own assignment is gone; the default row is not its business
    assert [r["target"] for r in client.get("/api/v1/assignments", headers=PUB).json()] == ["default"]
    assert client.delete("/api/v1/devices/scoreboard-1", headers=PUB).status_code == 404
    # the device is gone from the public preview list too, and its page 404s
    assert client.get("/api/v1/preview/devices").json() == []
    assert client.get("/preview/scoreboard-1").status_code == 404


def test_content_thumb_is_the_first_frame_and_is_public(client):
    arr = rgb(64, 32, marks=[(3, 4)])
    cid = upload(client, png(arr)).json()["id"]
    r = client.get(f"/api/v1/content/{cid}/thumb.png", headers=PUB)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"/api/v1/content/{cid}/thumb.png").status_code == 200
    assert client.get("/api/v1/content/nope/thumb.png").status_code == 404


def test_deleting_used_content_can_remove_it_from_playlists(client):
    cid = upload(client, png(rgb(64, 32))).json()["id"]
    other = upload(client, png(rgb(64, 32, color=(0, 255, 0)))).json()["id"]
    client.put(
        "/api/v1/playlists/scores",
        json={"items": [{"content_id": cid}, {"content_id": other}]},
        headers=PUB,
    )
    r = client.delete(f"/api/v1/content/{cid}?remove_from_playlists=true", headers=PUB)
    assert r.status_code == 200
    assert r.json()["removed_from_playlists"] == ["scores"]
    assert [i["content_id"] for i in client.get("/api/v1/playlists").json()[0]["items"]] == [other]
    assert client.get("/api/v1/content").json()[0]["id"] == other


def test_playlist_warns_when_its_frames_exceed_an_assigned_device_budget(client):
    frames = [png(rgb(8, 8, color=(i * 5, 0, 0))) for i in range(40)]
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, data in enumerate(frames):
            zf.writestr(f"frame_{i:02d}.png", data)
    cid = upload(client, buf.getvalue(), filename="anim.zip").json()["id"]
    geom = {"width": 64, "height": 64, "rotation": 0, "mirror": 0}
    client.put("/api/v1/playlists/scores", json={"items": [{"content_id": cid}]}, headers=PUB)
    client.get("/api/v1/device/wall-a/manifest", params=geom, headers=DEV)
    assert client.put("/api/v1/assign/device:wall-a", json={"playlist": "scores"}, headers=PUB).status_code == 200
    r = client.put("/api/v1/playlists/scores", json={"items": [{"content_id": cid}]}, headers=PUB)
    assert r.status_code == 200 and r.json()["warnings"]
    assert "31" in r.json()["warnings"][0] and "wall-a" in r.json()["warnings"][0]
    # the page shows the same budget and truncation signal
    page = client.get(MANAGE).text
    assert "framesBudget" in page and "TRUNCATED" in page and "missing" in page


def test_manifest_and_preview_report_missing_playlist_content(client):
    keep = upload(client, png(rgb(64, 32))).json()["id"]
    gone = upload(client, png(rgb(64, 32, color=(0, 0, 255)))).json()["id"]
    client.put(
        "/api/v1/playlists/p",
        json={"items": [{"content_id": keep}, {"content_id": gone}]},
        headers=PUB,
    )
    geom = {"width": 64, "height": 32, "rotation": 0, "mirror": 0}
    client.get("/api/v1/device/wall-a/manifest", params=geom, headers=DEV)
    client.put("/api/v1/assign/device:wall-a", json={"playlist": "p"}, headers=PUB)
    client.delete(f"/api/v1/content/{gone}?force=true", headers=PUB)
    manifest = client.get("/api/v1/device/wall-a/manifest", params=geom, headers=DEV).json()
    preview = client.get("/api/v1/device/wall-a/preview").json()
    assert manifest["missing"] == 1 and preview["missing"] == 1
    assert manifest["clip"] is not None

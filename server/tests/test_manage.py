"""The manage page: a shell that holds nothing, plus the write routes it calls.

The page must be safe to serve unauthenticated — it is a form, not data — and
everything it does must go through the same publish-scoped API as curl.
"""

from conftest import DEV, PUB, png, rgb, upload

MANAGE = "/manage"


def test_manage_page_is_a_shell_with_no_data_in_it(client):
    page = client.get(MANAGE)
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    # the page carries no credentials of its own: it asks for one and keeps it
    # in sessionStorage, never localStorage, and never in the URL
    assert "localStorage" not in page.text
    assert "sessionStorage" in page.text
    assert "publish token" in page.text
    assert 'type=password' in page.text
    # nothing is fetched before a token is given: the body starts hidden
    assert "id=body hidden" in page.text
    # and no device or playlist name is baked into the markup
    assert "scoreboard" not in page.text


def test_manage_page_does_not_expose_write_routes_without_a_token(client):
    for method, path in (
        ("get", "/api/v1/devices"),
        ("get", "/api/v1/assignments"),
        ("get", "/api/v1/playlists"),
        ("get", "/api/v1/content"),
    ):
        assert getattr(client, method)(path).status_code == 401, path
    assert client.delete("/api/v1/devices/x").status_code == 401
    assert client.delete("/api/v1/assign/default").status_code == 401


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


def test_content_thumb_is_the_first_frame_and_stays_gated(client):
    arr = rgb(64, 32, marks=[(3, 4)])
    cid = upload(client, png(arr)).json()["id"]
    r = client.get(f"/api/v1/content/{cid}/thumb.png", headers=PUB)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"/api/v1/content/{cid}/thumb.png").status_code == 401
    assert client.get("/api/v1/content/nope/thumb.png", headers=PUB).status_code == 404

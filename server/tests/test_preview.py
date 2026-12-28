import io

import numpy as np
from conftest import DEV, PUB, png, rgb, upload
from PIL import Image

WALL = {
    "width": 64,
    "height": 64,
    "panel_width": 64,
    "panel_height": 32,
    "panel_rotations": "180,0",
}
MANIFEST = "/api/v1/device/scoreboard-1/manifest"


def publish_wall(
    client, frame: np.ndarray, device="scoreboard-1", playlist="wall", **geom
):
    assert upload(client, png(frame)).status_code == 201
    cid = client.get("/api/v1/content", headers=PUB).json()[-1]["id"]
    client.put(
        f"/api/v1/playlists/{playlist}",
        json={"items": [{"content_id": cid, "duration_ms": 4000}]},
        headers=PUB,
    )
    client.put(
        f"/api/v1/assign/device:{device}", json={"playlist": playlist}, headers=PUB
    )
    assert (
        client.get(
            f"/api/v1/device/{device}/manifest", params={**WALL, **geom}, headers=DEV
        ).status_code
        == 200
    )
    return cid


def test_preview_json_matches_what_the_device_is_served(client):
    publish_wall(client, rgb(64, 64, marks=[(0, 0)]))
    manifest = client.get(MANIFEST, params=WALL, headers=DEV).json()
    body = client.get("/api/v1/device/scoreboard-1/preview", headers=DEV).json()
    assert body["playlist"] == "wall"
    assert body["clip"]["hash"] == manifest["clip"]["hash"]
    assert body["clip"]["frame_count"] == 1 and body["clip"]["duration_ms"] == 4000
    assert "brightness" not in body and "fade_ms" not in body
    assert body["online"] is True  # it just polled
    assert body["geometry"].startswith("64x64; 1x2 of 64x32")


def test_preview_reports_offline_when_the_board_has_not_polled_recently(
    client, settings
):
    publish_wall(client, rgb(64, 64))
    # age the device row: the case the preview exists for (wall switched off)
    import sqlite3

    con = sqlite3.connect(settings.db_path)
    con.execute("UPDATE devices SET last_seen='2026-01-01T00:00:00+00:00'")
    con.commit()
    con.close()
    body = client.get("/api/v1/device/scoreboard-1/preview", headers=DEV).json()
    assert body["online"] is False
    assert body["age_s"] > 60
    assert body["clip"] is not None  # still says what should be showing


def test_preview_png_is_the_device_view_not_a_panel_flipped_frame(client):
    # a single white pixel at (0,0) on the 64x64 logical canvas: the server
    # flips the top panel, so the served clip has it at (63, 31). The preview
    # must undo that and put it back at (0, 0) — the viewer's top-left.
    publish_wall(client, rgb(64, 64, marks=[(0, 0)]))
    r = client.get("/api/v1/device/scoreboard-1/preview.png", headers=DEV)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    assert img.size == (64, 64)
    assert img.getpixel((0, 0)) == (255, 255, 255)
    assert img.getpixel((63, 31)) == (0, 0, 0)
    assert (
        r.headers["x-clip-hash"]
        == client.get(MANIFEST, params=WALL, headers=DEV).json()["clip"]["hash"]
    )


def test_preview_gif_is_animated_only_when_the_clip_is(client):
    publish_wall(client, rgb(64, 64, marks=[(0, 0)]))
    still = client.get("/api/v1/device/scoreboard-1/preview.gif", headers=DEV)
    assert still.status_code == 200 and still.headers["content-type"] == "image/gif"
    assert Image.open(io.BytesIO(still.content)).n_frames == 1

    # a 3-frame zip: the GIF should carry all three frames at the wall's pace
    import zipfile

    frames = [png(rgb(64, 64, color=(i * 80, 0, 0))) for i in range(3)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, data in enumerate(frames):
            zf.writestr(f"frame_{i:02d}.png", data)
    assert upload(client, buf.getvalue(), filename="anim.zip").status_code == 201
    cid = client.get("/api/v1/content", headers=PUB).json()[-1]["id"]
    client.put(
        "/api/v1/playlists/anim", json={"items": [{"content_id": cid}]}, headers=PUB
    )
    client.put(
        "/api/v1/assign/device:scoreboard-1", json={"playlist": "anim"}, headers=PUB
    )
    client.get(MANIFEST, params=WALL, headers=DEV)
    gif = client.get("/api/v1/device/scoreboard-1/preview.gif", headers=DEV)
    assert Image.open(io.BytesIO(gif.content)).n_frames == 3


def test_preview_is_public_and_read_only(client):
    """Looking is public (a token over plaintext HTTP hides nothing); mutating
    stays publish-scoped, and an unknown device is still a typed 404."""
    cid = publish_wall(client, rgb(64, 64))
    for path in (
        "/api/v1/device/scoreboard-1/preview",
        "/api/v1/device/scoreboard-1/preview.png",
        "/api/v1/device/scoreboard-1/preview.gif",
        "/api/v1/content",
        "/api/v1/playlists",
        "/api/v1/assignments",
        "/api/v1/claims",
        f"/api/v1/content/{cid}/thumb.png",
    ):
        assert client.get(path).status_code == 200, path
        # presenting a token changes nothing: same 200, same bytes
        assert client.get(path, headers=PUB).status_code == 200, path
    assert client.get("/api/v1/device/never-seen/preview").status_code == 404
    unknown = client.get("/api/v1/device/never-seen/preview.png")
    assert unknown.status_code == 404 and unknown.json()["detail"] == "unknown device"
    # write routes stay gated
    assert client.get("/api/v1/devices").status_code == 401
    assert client.put("/api/v1/playlists/x", json={"items": []}).status_code == 401
    assert client.delete(f"/api/v1/content/{cid}").status_code == 401
    assert client.put("/api/v1/claims/manual", json={"playlist": "x"}).status_code == 401


def test_preview_with_no_assignment_says_so(client):
    assert client.get(MANIFEST, params=WALL, headers=DEV).status_code == 200
    body = client.get("/api/v1/device/scoreboard-1/preview", headers=DEV).json()
    assert body["clip"] is None and body["playlist"] is None
    r = client.get("/api/v1/device/scoreboard-1/preview.png", headers=DEV)
    assert r.status_code == 404 and r.json()["detail"] == "no assignment"
    r = client.get("/api/v1/device/scoreboard-1/preview.gif", headers=DEV)
    assert r.status_code == 404 and r.json()["detail"] == "no assignment"


def test_pages_escape_strings_that_come_from_the_api():
    """Device ids and playlist names are attacker-supplied text as far as the
    page is concerned: an id or a name with markup in it must not run."""
    from app import page

    assert "esc(d.id)" in page.index_shell()
    assert "esc(d.assignment" in page.index_shell()
    # a </script> in an id must not close the script block it sits in
    assert "</script><script>" not in page.device_shell("</script><script>")


def test_preview_pages_need_no_token(client):
    publish_wall(client, rgb(64, 64))
    page = client.get("/preview/scoreboard-1")
    assert page.status_code == 200 and page.headers["content-type"].startswith(
        "text/html"
    )
    assert "/preview.gif" in page.text  # the page knows where the picture comes from
    assert "Authorization" not in page.text  # and asks for no credentials
    assert "sessionStorage" not in page.text
    assert client.get("/preview/never-seen").status_code == 404
    index = client.get("/")
    assert index.status_code == 200 and "/api/v1/preview/devices" in index.text
    assert "Authorization" not in index.text
    # the public list carries geometry, liveness and the budget the page needs
    listing = client.get("/api/v1/preview/devices").json()
    assert set(listing[0]) == {
        "id",
        "width",
        "height",
        "panel_width",
        "panel_height",
        "panel_rotations",
        "rotation",
        "mirror",
        "last_seen",
        "assignment",
        "online",
        "poll_interval_ms",
        "max_clip_bytes",
    }


def test_slow_polling_wall_is_online_on_the_page_and_in_preview(client, settings):
    import sqlite3
    from datetime import datetime, timedelta, timezone

    publish_wall(client, rgb(64, 64))
    client.put(
        "/api/v1/assign/device:scoreboard-1",
        json={"poll_interval_ms": 300000},  # 5 min
        headers=PUB,
    )
    client.get(MANIFEST, params=WALL, headers=DEV)
    two_min_ago = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat(
        timespec="seconds"
    )
    con = sqlite3.connect(settings.db_path)
    con.execute("UPDATE devices SET last_seen=?", (two_min_ago,))
    con.commit()
    con.close()
    preview = client.get("/api/v1/device/scoreboard-1/preview").json()
    listing = client.get("/api/v1/preview/devices").json()[0]
    assert preview["online"] is True and listing["online"] is True
    assert listing["poll_interval_ms"] == 300000
    page = client.get("/manage").text
    assert "d.online" in page  # uses the server's liveness, not a 60 s cut
    assert "Date.now() - Date.parse(d.last_seen)) > 60000" not in page


def test_quarter_turn_panel_profile_is_served_and_previewed_upright(client):
    wall = {
        "width": 64, "height": 64, "rotation": 0, "mirror": 0,
        "panel_width": 64, "panel_height": 32, "panel_rotations": "270,90",
    }
    # viewer frame 64x64: two 32x64 strips side by side
    assert upload(client, png(rgb(64, 64, marks=[(0, 0)]))).status_code == 201
    cid = client.get("/api/v1/content").json()[-1]["id"]
    client.put("/api/v1/playlists/turn", json={"items": [{"content_id": cid}]}, headers=PUB)
    client.put("/api/v1/assign/device:turn", json={"playlist": "turn"}, headers=PUB)
    r = client.get("/api/v1/device/turn/manifest", params={**wall, "panel_mounting": "270,90"}, headers=DEV)
    # panel_mounting alias is accepted too
    assert r.status_code == 200
    png_r = client.get("/api/v1/device/turn/preview.png")
    assert png_r.status_code == 200
    img = Image.open(io.BytesIO(png_r.content)).convert("RGB")
    assert img.size == (64, 64) and img.getpixel((0, 0)) == (255, 255, 255)
    bad = client.get(MANIFEST, params={**WALL, "panel_rotations": "45,0"}, headers=DEV)
    assert bad.status_code == 400
    mixed = client.get(MANIFEST, params={**WALL, "panel_rotations": "0,90"}, headers=DEV)
    assert mixed.status_code == 400

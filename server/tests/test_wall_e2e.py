"""tools/wall against a real (in-process) server.

The toolkit's own tests cover claims and layout in isolation; this is the only
place its HTTP side runs: upload -> playlist -> assign -> manifest, that a
republish replaces the content row instead of leaking one, and that the
switchboard follows claims and falls back when a winner's playlist is unknown.
"""

import sys
from pathlib import Path

import pytest
from conftest import png, rgb, upload
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "wall"))

import claims  # noqa: E402
import publish  # noqa: E402
import switchboard  # noqa: E402

PUB = {"Authorization": "Bearer pub-token"}
DEV = {"Authorization": "Bearer dev-token"}
GEOM = {
    "width": 64,
    "height": 64,
    "rotation": 0,
    "mirror": 0,
    "max_clip_bytes": 131072,
    "panel_width": 64,
    "panel_height": 32,
    "panel_rotations": "180,0",
}
DEVICE = "agent-test"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(claims, "STATE", tmp_path)
    monkeypatch.setattr(claims, "CLAIMS", tmp_path / "claims")
    monkeypatch.setattr(switchboard, "TOKEN", "pub-token")
    monkeypatch.setattr(publish, "TOKEN", "pub-token")


@pytest.fixture
def device(client):
    """A registered device with one uploaded image and `idle`/`countdown` playlists."""
    assert client.get(f"/api/v1/device/{DEVICE}/manifest", params=GEOM, headers=DEV).status_code == 200
    ids = {}
    for i, name in enumerate(("idle", "countdown", "card")):
        assert upload(client, png(rgb(64, 64, (i * 60, 0, 0))), name=name).status_code == 201
        ids[name] = client.get("/api/v1/content", headers=PUB).json()[0]["id"]
        client.put(
            f"/api/v1/playlists/{name}",
            json={"items": [{"content_id": ids[name], "duration_ms": 1000}]},
            headers=PUB,
        )
    return ids


def assignment(client):
    devs = client.get("/api/v1/devices", headers=PUB).json()
    return next(d["assignment"] for d in devs if d["id"] == DEVICE)


def card_png(tmp_path, color=(0, 0, 200)):
    path = tmp_path / "card.png"
    Image.new("RGB", (64, 64), color).save(path)
    return str(path)


def test_publish_assigns_and_the_manifest_serves_the_clip(client, device, tmp_path):
    cid = publish.publish(card_png(tmp_path), "card", DEVICE, hold_ms=4000, client=client)
    assert assignment(client) == "card"
    manifest = client.get(f"/api/v1/device/{DEVICE}/manifest", params=GEOM, headers=DEV).json()
    assert manifest["clip"]["frame_count"] == 1
    assert manifest["clip"]["duration_ms"] == 4000
    assert client.get(manifest["clip"]["url"], headers=DEV).status_code == 200
    assert cid in [c["id"] for c in client.get("/api/v1/content", headers=PUB).json()]


def test_republish_replaces_content_instead_of_leaking(client, device, tmp_path):
    publish.publish(card_png(tmp_path, (255, 0, 0)), "card", DEVICE, client=client)
    publish.publish(card_png(tmp_path, (0, 255, 0)), "card", DEVICE, client=client)
    # each playlist keeps its own row; the card playlist's replaced row is gone
    assert len(client.get("/api/v1/content", headers=PUB).json()) == 3


def test_switchboard_follows_claims_then_falls_back(client, device):
    claims.claim("countdown", "countdown", 80, 60)
    assert switchboard.tick(client, DEVICE, "idle") == "countdown"
    assert assignment(client) == "countdown"
    claims.claim("card", "card", 200, 60)
    assert switchboard.tick(client, DEVICE, "idle", "countdown") == "card"
    claims.withdraw("card")
    claims.withdraw("countdown")
    assert switchboard.tick(client, DEVICE, "idle", "card") == "idle"
    assert assignment(client) == "idle"


def test_an_expired_claim_loses(client, device):
    claims.claim("card", "card", 200, -1)
    assert switchboard.tick(client, DEVICE, "idle") == "idle"


def test_unknown_winner_playlist_falls_back_instead_of_stalling(client, device):
    claims.claim("ghost", "ghost", 100, 60)
    assert switchboard.tick(client, DEVICE, "idle") == "idle"
    assert assignment(client) == "idle"


def test_manual_claim_on_the_server_beats_services_until_resumed(client, device):
    claims.claim("gamecast", "countdown", 100, 60)
    # a human pick from /manage is a permanent p1000 claim on the server
    r = client.put(
        "/api/v1/claims/manual",
        headers=PUB,
        json={"playlist": "card", "priority": 1000, "ttl_s": None,
              "note": "picked on /manage"},
    )
    assert r.status_code == 200 and r.json()["expires_at"] is None
    assert switchboard.tick(client, DEVICE, "idle") == "card"
    assert assignment(client) == "card"
    # claims list exposes it read-only, including the mirrored service claim
    listed = {c["name"]: c for c in client.get("/api/v1/claims").json()}
    assert listed["manual"]["priority"] == 1000 and listed["manual"]["source"] == "manual"
    assert listed["gamecast"]["source"] == "service"

    # Resume automatic deletes the manual claim; the service takes over again
    assert client.delete("/api/v1/claims/manual", headers=PUB).status_code == 200
    assert switchboard.tick(client, DEVICE, "idle", "card") == "countdown"
    assert assignment(client) == "countdown"
    assert "manual" not in {c["name"] for c in client.get("/api/v1/claims").json()}

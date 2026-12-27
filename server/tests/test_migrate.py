"""Server-mediated device migration: the manifest carries a one-shot move.

Moving a board used to need an open config port on the board itself. Here the
authority sits next to the publish token: queue a move, the board picks it up
on its next poll, and the queue is empty afterwards.
"""

from conftest import DEV, PUB

GEOM = {"width": 64, "height": 32, "rotation": 0, "mirror": 0}
DEVICE = "wall-1"


def register(client):
    assert client.get(f"/api/v1/device/{DEVICE}/manifest", params=GEOM, headers=DEV).status_code == 200


def test_migrate_is_delivered_once_with_the_manifest(client):
    register(client)
    r = client.post(
        f"/api/v1/devices/{DEVICE}/migrate",
        json={"server_url": "http://192.168.1.9:8090"},
        headers=PUB,
    )
    assert r.status_code == 200
    first = client.get(f"/api/v1/device/{DEVICE}/manifest", params=GEOM, headers=DEV)
    assert first.json()["migrate_url"] == "http://192.168.1.9:8090"
    second = client.get(f"/api/v1/device/{DEVICE}/manifest", params=GEOM, headers=DEV)
    assert second.json()["migrate_url"] is None
    # the payload changed, so a board holding the previous ETag is not left on a 304
    assert first.json()["version"] != second.json()["version"]


def test_migrate_needs_publish_scope_and_a_known_device(client):
    register(client)
    body = {"server_url": "http://192.168.1.9:8090"}
    assert client.post(f"/api/v1/devices/{DEVICE}/migrate", json=body).status_code == 401
    assert client.post(f"/api/v1/devices/{DEVICE}/migrate", json=body, headers=DEV).status_code == 403
    assert client.post("/api/v1/devices/nobody/migrate", json=body, headers=PUB).status_code == 404


def test_migrate_validates_the_url(client):
    register(client)
    for bad in (
        {"server_url": "192.168.1.9:8090"},        # no scheme
        {"server_url": ""},
        {"server_url": "http://" + "x" * 200},     # longer than the board's MAX_URL
    ):
        r = client.post(f"/api/v1/devices/{DEVICE}/migrate", json=bad, headers=PUB)
        assert r.status_code in (400, 422), bad


def test_a_preview_does_not_swallow_the_pending_move(client):
    register(client)
    client.post(
        f"/api/v1/devices/{DEVICE}/migrate",
        json={"server_url": "http://192.168.1.9:8090"},
        headers=PUB,
    )
    assert client.get(f"/api/v1/device/{DEVICE}/preview").status_code == 200
    manifest = client.get(f"/api/v1/device/{DEVICE}/manifest", params=GEOM, headers=DEV)
    assert manifest.json()["migrate_url"] == "http://192.168.1.9:8090"

import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app

PUB = {"Authorization": "Bearer pub-token"}
DEV = {"Authorization": "Bearer dev-token"}


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path,
        publish_token="pub-token",
        device_token="dev-token",
    )


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def rgb(w, h, color=(0, 0, 0), marks=()):
    """Solid canvas with white pixels at the given (x, y) marks."""
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[:, :] = color
    for x, y in marks:
        arr[y, x] = (255, 255, 255)
    return arr


def png(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def upload(client, data: bytes, filename="frame.png", **form):
    return client.post(
        "/api/v1/content",
        headers=PUB,
        files={"file": (filename, data, "application/octet-stream")},
        data=form,
    )

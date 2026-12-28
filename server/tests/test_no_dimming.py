"""Dimming belongs in the renderer; client/server have no brightness model."""

import importlib.util
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]


def load_dim():
    path = ROOT / "skills" / "led-panel-publish" / "scripts" / "dim.py"
    spec = importlib.util.spec_from_file_location("skill_dim", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lvl(r, g, b):
    return tuple(
        round(255 * (v / m) ** (1 / 2.6)) for v, m in ((r, 7), (g, 7), (b, 3))
    )


def levels(pixel):
    return tuple(round((v / 255) ** 2.6 * m) for v, m in zip(pixel, (7, 7, 3)))


def test_scale_levels_dims_in_rgb332_level_space():
    dim = load_dim()
    src = Image.new("RGB", (1, 1), lvl(7, 7, 3))
    assert levels(dim.scale_levels(src, 1.0).getpixel((0, 0))) == (7, 7, 3)
    assert levels(dim.scale_levels(src, 0.6).getpixel((0, 0))) == (4, 4, 2)
    assert dim.scale_levels(src, 0.0).getpixel((0, 0)) == (0, 0, 0)
    # hue survives: level-space multiply keeps channel ratios near the grid
    purple = Image.new("RGB", (1, 1), lvl(3, 1, 3))
    out = levels(dim.scale_levels(purple, 0.5).getpixel((0, 0)))
    assert out[0] >= out[1] and out[2] >= out[1]
    try:
        dim.scale_levels(src, 1.5)
        assert False, "level > 1 should raise"
    except ValueError:
        pass


def test_client_has_no_brightness_or_fade_state():
    code = (ROOT / "client" / "code.py").read_text()
    for token in ("apply_level", "BRIGHTNESS_STEPS", "brightness", "fade_ms", "fading"):
        assert token not in code, token
    assert "poll_interval_ms" in code and "migrate_url" in code

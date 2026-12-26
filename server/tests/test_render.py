import importlib.util
from pathlib import Path

import numpy as np

from app import render
from conftest import rgb

WHITE = 255


def markers(indices: np.ndarray) -> list[tuple[int, int]]:
    ys, xs = np.where(indices == WHITE)
    return list(zip(xs.tolist(), ys.tolist()))


def test_rotation_and_mirror_move_the_marker():
    tall = rgb(32, 64, marks=[(0, 0)])
    wide = rgb(64, 32, marks=[(0, 0)])
    cases = {
        (0, False): (wide, (0, 0)),
        (0, True): (wide, (63, 0)),
        (180, False): (wide, (63, 31)),
        (90, False): (tall, (63, 0)),
        (90, True): (tall, (0, 0)),
        (270, False): (tall, (0, 31)),
        (270, True): (tall, (63, 31)),
    }
    for (rotation, mirror), (src, expected) in cases.items():
        frame = render.render_frame(src, render.Profile(64, 32, rotation, mirror))
        indices = np.frombuffer(frame, dtype=np.uint8).reshape(32, 64)
        assert markers(indices) == [expected], (rotation, mirror)


def test_identical_size_is_copied_not_resampled():
    src = rgb(64, 32, marks=[(5, 7)])
    assert render.fit_to_logical(src, 64, 32) is src


def test_letterbox_scales_nearest_and_pads_black():
    # 64x64 -> 32x32 at x offset 16; the 2x2 white block collapses to one pixel.
    src = rgb(64, 64, marks=[(0, 0), (1, 0), (0, 1), (1, 1)])
    fitted = render.fit_to_logical(src, 64, 32)
    indices = render.quantize_rgb332(fitted)
    assert fitted.shape == (32, 64, 3)
    assert markers(indices) == [(16, 0)]
    assert indices[:, :16].max() == 0


def test_upside_down_panel_is_flipped_server_side():
    # 64x64 wall: framebuffer rows 0-31 = top panel, 32-63 = bottom.
    # Mounting: top panel upside down -> panel_rotations "180,0".
    src = rgb(64, 64, marks=[(0, 0)])
    profile = render.Profile(64, 64, 0, False, 64, 32, (180, 0))
    frame = render.render_frame(src, profile)
    indices = np.frombuffer(frame, dtype=np.uint8).reshape(64, 64)
    # The top panel's data is flipped, so the viewer-visible top-left pixel of
    # the wall lands at framebuffer (63, 31); the bottom panel is untouched.
    assert markers(indices) == [(63, 31)]


def test_single_panel_is_untouched_by_panel_orientation():
    src = rgb(64, 32, marks=[(0, 0)])
    plain = render.render_frame(src, render.Profile(64, 32))
    with_panels = render.render_frame(src, render.Profile(64, 32, 0, False, 64, 32, (0,)))
    assert plain == with_panels


def test_palette_matches_spec_and_client_copy():
    palette = render.rgb332_palette()
    assert len(palette) == 256
    client = Path(__file__).resolve().parents[2] / "client" / "palette.py"
    spec = importlib.util.spec_from_file_location("client_palette", client)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert [tuple(c) for c in module.PALETTE] == palette, (
        "client/palette.py is stale; run tools/gen_palette.py"
    )

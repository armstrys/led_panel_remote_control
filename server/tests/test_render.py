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


def test_quarter_turn_panels_are_mountable_and_reversible():
    # Two 64x32 panels mounted on their side, side by side: viewer wall is
    # 64x64, native buffer is still 64x64 (two 64x32 tiles stacked).
    profile = render.Profile(64, 64, 0, False, 64, 32, (270, 90))
    assert render.viewer_size(profile) == (64, 64)
    src = rgb(64, 64, marks=[(0, 0), (32, 0), (63, 63)])
    frame = render.render_frame(src, profile)
    indices = np.frombuffer(frame, dtype=np.uint8).reshape(64, 64)
    viewer = render.unorient_panels(indices, profile)
    expected = render.quantize_rgb332(src)
    assert np.array_equal(viewer, expected)

    # A single panel on its side: viewer wall 32x64, native buffer 64x32.
    single = render.Profile(64, 32, 0, False, 64, 32, (90,))
    assert render.viewer_size(single) == (32, 64)
    tall = rgb(32, 64, marks=[(0, 0), (31, 63)])
    frame = render.render_frame(tall, single)
    assert len(frame) == 64 * 32
    indices = np.frombuffer(frame, dtype=np.uint8).reshape(32, 64)
    assert np.array_equal(
        render.unorient_panels(indices, single), render.quantize_rgb332(tall)
    )


def test_quarter_turn_grid_axes_swap_for_four_in_a_row():
    # Four 64x32 panels on their side, one row: viewer 128x64, native 64x128.
    profile = render.Profile(64, 128, 0, False, 64, 32, (90, 90, 90, 90))
    layout = render.panel_layout(profile)
    assert (layout["across_v"], layout["down_v"]) == (4, 1)
    assert (layout["viewer_w"], layout["viewer_h"]) == (128, 64)
    src = rgb(128, 64, marks=[(0, 0), (32, 0), (96, 63)])
    frame = render.render_frame(src, profile)
    indices = np.frombuffer(frame, dtype=np.uint8).reshape(128, 64)
    assert np.array_equal(
        render.unorient_panels(indices, profile), render.quantize_rgb332(src)
    )


def test_two_panels_90_90_matches_variant_e_canvas():
    """The board's real 64x64 mounting, pinned against the transform confirmed
    on glass: slice into two viewer columns; panel 1 CCW then 180 (= CW), panel
    2 CW; stack into the native buffer."""
    viewer = (np.arange(64 * 64) % 251).astype(np.uint8).reshape(64, 64)
    left, right = viewer[:, :32], viewer[:, 32:]
    top = np.rot90(np.rot90(left, 1), 2)   # panel 1: CCW, then 180 to undo old flip
    bottom = np.rot90(right, -1)           # panel 2: CW
    expected = np.vstack([top, bottom])
    profile = render.Profile(64, 64, 0, False, 64, 32, (90, 90))
    got = render.orient_panels(viewer, profile)
    assert got.shape == (64, 64)
    assert np.array_equal(got, expected)
    assert np.array_equal(render.unorient_panels(got, profile), viewer)


def test_mixed_quarter_turn_on_rectangular_panels_is_rejected():
    import pytest

    profile = render.Profile(64, 64, 0, False, 64, 32, (0, 90))
    with pytest.raises(ValueError, match="mix"):
        render.panel_layout(profile)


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

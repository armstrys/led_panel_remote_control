"""Layout guards for the 128x64 screens.

The regression these exist for: the gamecast looked fine in a vision
description and was in fact a pile-up — size-40 scores running to x=48 with
`3RD & 7` starting at x=42, and the field strip painting over the bottoms of
the digits. "Looks right" is not a gate. A measured one is.
"""

from __future__ import annotations

import pytest
import wall4
from wall4 import H, W


def _boxes(render) -> list[tuple[str, int, int, int, int]]:
    render()
    return list(wall4._BOXES)


def test_no_text_overlap_on_the_gamecast() -> None:
    wall4.render_gamecast()
    assert wall4.overlaps() == []


def test_no_text_overlap_on_the_countdown() -> None:
    wall4.render_countdown()
    assert wall4.overlaps() == []


def test_no_text_overlap_on_the_newyear() -> None:
    wall4.render_newyear()
    assert wall4.overlaps() == []


@pytest.mark.parametrize(
    "away,home",
    [("CIN", "IND"), ("LAR", "JAX"), ("WAS", "NE"), ("TB", "SF")],
)
def test_gamecast_survives_the_widest_team_names(away: str, home: str) -> None:
    g = wall4.demo()
    g.away.abbr, g.home.abbr = away, home
    wall4.render_gamecast(g)
    assert wall4.overlaps() == []


@pytest.mark.parametrize("away,home", [(120, 7), (0, 3), (99, 99), (7, 42)])
def test_gamecast_survives_score_spreads(away: int, home: int) -> None:
    g = wall4.demo()
    g.away.score, g.home.score = away, home
    wall4.render_gamecast(g)
    assert wall4.overlaps() == []


def test_every_box_is_inside_the_canvas() -> None:
    for render in (
        wall4.render_gamecast,
        wall4.render_countdown,
        wall4.render_newyear,
    ):
        render()
        for label, x0, y0, x1, y1 in wall4._BOXES:
            assert 0 <= x0 and x1 <= W, f"{label} runs off the width"
            assert 0 <= y0 and y1 <= H, f"{label} runs off the height"


def test_gamecast_text_never_sits_in_the_field_or_the_bar() -> None:
    """The field strip and the win-probability bar are shapes; text may not
    land in them (the original bug was the strip drawn over the digits)."""
    wall4.render_gamecast()
    shapes = [b for b in wall4._BOXES if b[0].startswith("[")]
    texts = [b for b in wall4._BOXES if not b[0].startswith("[")]
    assert shapes, "the gamecast should trace its field and bar"
    for label, ax0, ay0, ax1, ay1 in texts:
        for _, bx0, by0, bx1, by1 in shapes:
            hit = ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1
            assert not hit, f"{label} overlaps a filled shape"


def test_screens_are_the_wall_size() -> None:
    assert wall4.render_gamecast().size == (W, H)
    assert wall4.render_countdown().size == (W, H)
    assert wall4.render_newyear().size == (W, H)

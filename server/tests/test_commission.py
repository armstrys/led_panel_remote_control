"""tools/commission.py: vocabulary parsing, self-check and settings output."""

import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import commission  # noqa: E402


def test_order_alphabet_parses_all_round_2_answers():
    assert commission.parse_order("reading order", 2) == ["A", "B"]
    assert commission.parse_order("reversed", 3) == ["C", "B", "A"]
    assert commission.parse_order("swap A/B", 2) == ["B", "A"]
    assert commission.parse_order("B A", 2) == ["B", "A"]
    with pytest.raises(ValueError):
        commission.parse_order("swap A/Z", 2)


def test_orient_alphabet_maps_words_to_clockwise_corrections():
    assert commission.parse_orient("A OK, B 180", 2) == {"A": 0, "B": 180}
    assert commission.parse_orient("A CCW B CW", 2) == {"A": 270, "B": 90}
    assert commission.parse_orient("A MIRRORED", 1) == {"A": "MIRRORED"}
    with pytest.raises(ValueError):
        commission.parse_orient("A OK", 2)  # missing B
    with pytest.raises(ValueError):
        commission.parse_orient("A WAT", 1)


def test_settings_lines_are_exact_and_flag_mirrored_or_swapped():
    lines = commission.settings_lines(64, 32, 2, 1, {"A": 270, "B": 90})
    assert lines == [
        "PANEL_WIDTH = 64",
        "PANEL_HEIGHT = 32",
        "PANELS_ACROSS = 2",
        "PANELS_DOWN = 1",
        'PANEL_ROTATIONS = "270,90"',
    ]
    swapped = commission.settings_lines(64, 32, 2, 1, {"A": 0, "B": 180}, ["B", "A"])
    assert any("reading order" in line for line in swapped)
    with pytest.raises(ValueError, match="MIRRORED"):
        commission.settings_lines(64, 32, 2, 1, {"A": "MIRRORED", "B": 0})


def test_self_check_round_trips_quarter_turn_profile_and_finds_no_ambiguity():
    profile = commission.profile_for(
        64, 32, 2, 1, {"A": 270, "B": 90}
    )
    card = commission.viewer_card(profile)
    ok, why = commission.self_check(profile, card)
    assert ok, why
    assert commission.ambiguous_corrections(profile, card) == {}

    # A solid tile looks identical at every rotation: say so instead of asking.
    from PIL import Image

    solid = Image.new("RGB", (64, 32), (0, 0, 0))
    ambiguous = commission.ambiguous_corrections(
        commission.profile_for(32, 32, 2, 1), solid
    )
    assert ambiguous.get("A") == [0, 90, 180, 270]

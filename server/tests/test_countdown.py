"""The countdown is a generic starter: caller target/label, no built-in event."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "wall"))

import countdown  # noqa: E402
import countdown_loop  # noqa: E402
import countdown_tall  # noqa: E402
import wall4  # noqa: E402

TARGET = datetime(2030, 6, 1, 12, 0, tzinfo=timezone.utc)
NOW = datetime(2030, 6, 1, 11, 45, tzinfo=timezone.utc)


@pytest.mark.parametrize("module", [countdown, countdown_tall, wall4])
def test_renderers_require_a_caller_target_and_label(module):
    with pytest.raises(ValueError):
        module.render(NOW)
    assert not hasattr(module, "TARGET")
    assert not hasattr(module, "TZ")


def test_countdown_renders_the_supplied_label_and_year():
    for module, size in ((countdown, (64, 64)), (countdown_tall, (64, 128))):
        assert module.render(NOW, TARGET, "LAUNCH").size == size
        assert module.render(TARGET, TARGET, "LAUNCH").size == size
    assert wall4.render_countdown(NOW, TARGET, "LAUNCH").size == (128, 64)
    assert wall4.render_reached("LAUNCH").size == (128, 64)


def test_parse_target_needs_an_offset_or_explicit_timezone():
    with pytest.raises(ValueError):
        countdown.parse_target("2030-06-01T12:00:00")
    utc = countdown.parse_target("2030-06-01T12:00:00", "UTC")
    assert utc.tzinfo is not None
    assert utc == TARGET
    assert countdown.parse_target("2030-06-01T12:00:00+00:00").timestamp() == TARGET.timestamp()


def test_countdown_starter_level_scales_the_frame_before_upload():
    full = countdown_loop.render_frame(countdown, TARGET, "LAUNCH", 1.0)
    dim = countdown_loop.render_frame(countdown, TARGET, "LAUNCH", 0.6)
    assert sum(dim.convert("L").tobytes()) < sum(full.convert("L").tobytes())


def test_countdown_starter_has_target_grace_level_and_scales_in_level_space():
    src = (ROOT / "tools" / "wall" / "countdown_loop.py").read_text()
    for token in ("--target", "required=True", "--grace-min", "--level", "scale_levels("):
        assert token in src, token
    assert "GRACE_S" not in src
    # no personal event/date hardcoded into the starter files
    for name in ("countdown.py", "countdown_tall.py", "countdown_loop.py", "wall4.py", "samples4.py"):
        text = (ROOT / "tools" / "wall" / name).read_text()
        for bad in ("2027", "America/Los_Angeles", "NEW YEAR", "HAPPY"):
            assert bad not in text, (name, bad)

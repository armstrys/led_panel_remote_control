"""Host tests for client/config.py - the device's pushed-config logic."""

import importlib.util
import json
from pathlib import Path

import pytest

CLIENT = Path(__file__).resolve().parents[2] / "client"


def load():
    spec = importlib.util.spec_from_file_location("client_config", CLIENT / "config.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_settings_defaults_are_overlaid_by_pushed_values():
    cfg = load()
    env = {"SERVER_URL": "http://old:8080", "DEVICE_ID": "wall-a", "DEVICE_TOKEN": "tok"}
    base = cfg.defaults(lambda k, d="": env.get(k, d))
    assert cfg.merge(base, None) == base
    merged = cfg.merge(base, {"server_url": "http://new:8080", "device_id": "wall-b"})
    assert merged["server_url"] == "http://new:8080"
    assert merged["device_id"] == "wall-b"
    assert merged["device_token"] == "tok"  # untouched
    # geometry from NVM overlays settings.toml too (reboot-applied push)
    geo = cfg.merge(base, {"panel_rotations": "270,90", "rotation": 90})
    assert geo["panel_rotations"] == "270,90" and geo["rotation"] == 90
    assert geo["panel_width"] == 64


def test_validate_accepts_pushable_and_rejects_the_rest():
    cfg = load()
    assert cfg.validate({"server_url": "http://new:8080"}) == {"server_url": "http://new:8080"}
    for bad in (
        {"server_url": "new:8080"},          # no scheme
        {"server_url": ""},
        {"device_id": 7},                    # not a string
        {"panel_width": "64"},               # geometry needs settings.toml
        {"brightness": "0.5"},               # not a pushable key
        {},                                  # nothing to change
        {"unknown": "x"},
    ):
        with pytest.raises(ValueError):
            cfg.validate(bad)
    with pytest.raises(ValueError):
        cfg.validate(["not", "a", "dict"])


def test_validate_accepts_geometry_and_classifies_reboot():
    cfg = load()
    live = cfg.validate({"panel_rotations": "270, 90", "rotation": 90, "mirror": True})
    assert live == {"panel_rotations": "270,90", "rotation": 90, "mirror": True}
    assert cfg.needs_reset(live) is False
    resize = cfg.validate({
        "panel_width": 32, "panel_height": 64, "panels_across": 2,
        "panels_down": 1, "max_clip_bytes": 65536,
    })
    assert resize["panels_across"] == 2 and cfg.needs_reset(resize) is True
    for bad in (
        {"panel_rotations": "45"},
        {"panel_rotations": 90},
        {"rotation": 45},
        {"mirror": "yes"},
        {"panel_width": 0},
        {"max_clip_bytes": 8},
    ):
        with pytest.raises(ValueError):
            cfg.validate(bad)


def test_nvm_record_round_trip_and_absent_nvm():
    cfg = load()
    nvm = bytearray(64)
    assert cfg.load_nvm(nvm) is None            # blank NVM
    assert cfg.load_nvm(None) is None            # boards without NVM
    assert cfg.save_nvm(None, {"server_url": "x"}) is False

    record = {"server_url": "http://new:8080", "device_id": "wall-b"}
    assert cfg.save_nvm(nvm, record) is True
    assert cfg.load_nvm(nvm) == record
    assert nvm[:4] == b"LPC2"                    # magic guards the record

    # a record bigger than the NVM is refused rather than truncated
    assert cfg.save_nvm(bytearray(16), {"server_url": "http://" + "x" * 40}) is False

    # garbage after the magic reads as "no record" instead of raising
    corrupt = bytearray(b"LPC2{not json\x00")
    assert cfg.load_nvm(corrupt) is None


def test_config_push_needs_the_boards_key():
    cfg = load()
    assert cfg.authorized("Bearer s3cret", "s3cret") is True
    assert cfg.authorized("Bearer s3cret\n", "s3cret") is True
    assert cfg.authorized("Bearer nope", "s3cret") is False
    assert cfg.authorized("bearer s3cret", "s3cret") is False   # scheme is case-sensitive
    assert cfg.authorized("", "s3cret") is False
    assert cfg.authorized("Bearer ", "s3cret") is False
    # no key provisioned on the board -> nothing is authorized, not everything
    assert cfg.authorized("Bearer ", "") is False
    assert cfg.authorized("Bearer anything", "") is False


def test_clear_nvm_drops_the_pushed_record():
    cfg = load()
    nvm = bytearray(64)
    assert cfg.clear_nvm(None) is False
    assert cfg.save_nvm(nvm, {"server_url": "http://new:8080"}) is True
    assert cfg.load_nvm(nvm) == {"server_url": "http://new:8080"}
    assert cfg.clear_nvm(nvm) is True
    assert cfg.load_nvm(nvm) is None              # settings.toml values win again

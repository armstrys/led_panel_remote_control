"""Deploy starters: generic units point at the tracked repo and carry PATH."""

from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2] / "tools" / "wall" / "deploy"


def test_generic_units_exist_and_point_at_this_repos_tools_wall():
    expected = {
        "led-switchboard.service": "switchboard.py",
        "led-countdown.service": "countdown_loop.py",
    }
    for name, script in expected.items():
        text = (DEPLOY / name).read_text()
        assert "WorkingDirectory=%h/projects/led_panel_remote_control/tools/wall" in text
        assert "EnvironmentFile=%h/.secrets/led-wall.env" in text
        # user units have a minimal PATH: uv lives in ~/.local/bin on the host
        assert "Environment=PATH=%h/.local/bin:" in text
        assert script in text
        assert "led_wall" not in text and "projects/led-wall/" not in text
    readme = (DEPLOY / "README.md").read_text()
    assert "systemctl --user" in readme
    assert "<date>" not in readme


def test_deploy_contains_only_generic_units():
    assert {p.name for p in DEPLOY.glob("*.service")} == {
        "led-switchboard.service",
        "led-countdown.service",
    }

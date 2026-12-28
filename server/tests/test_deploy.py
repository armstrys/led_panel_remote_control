"""Deploy starter: the switchboard unit points at the tracked repo and carries PATH."""

from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2] / "tools" / "wall" / "deploy"


def test_switchboard_unit_exists_and_points_at_this_repos_tools_wall():
    expected = {
        "led-switchboard.service": "switchboard.py",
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
    assert "<ISO8601>" in readme and "--target" in readme and "--level" in readme


def test_deploy_contains_only_generic_units():
    assert {p.name for p in DEPLOY.glob("*.service")} == {"led-switchboard.service"}

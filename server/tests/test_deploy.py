"""Wall services run from the tracked repo copy, not untracked directories."""

from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2] / "tools" / "wall" / "deploy"


def test_units_exist_and_point_at_this_repos_tools_wall():
    expected = {
        "led-switchboard.service": "switchboard.py",
        "led-countdown.service": "countdown_loop.py",
        "led-basketball.service": "basketball_gamecast.py",
    }
    for name, script in expected.items():
        text = (DEPLOY / name).read_text()
        assert "WorkingDirectory=%h/projects/led_panel_remote_control/tools/wall" in text
        assert "EnvironmentFile=%h/.secrets/led-wall.env" in text
        assert script in text
        assert "led_wall" not in text and "projects/led-wall/" not in text
    # the basketball service exits 0 after holding a final (and on a post-game
    # start), so systemd must not restart-loop it
    basketball = (DEPLOY / "led-basketball.service").read_text()
    assert "Restart=on-failure" in basketball and "Restart=always" not in basketball
    readme = (DEPLOY / "README.md").read_text()
    assert "systemctl --user" in readme
    assert "basketball_gamecast.py" in readme
    assert "not in this repo yet" not in readme
    assert "keep the old service disabled" not in readme


def test_basketball_renderer_and_logos_are_tracked_local_modules():
    wall = DEPLOY.parent
    for path in (
        wall / "basketball_gamecast.py",
        wall / "logos.py",
        wall / "templates" / "basketball_gamecast.py",
    ):
        assert path.is_file(), path
    assert "wallkit" not in (wall / "basketball_gamecast.py").read_text()

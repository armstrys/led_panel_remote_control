# Systemd units for the wall services

The tracked source of every wall service is `tools/wall/` in this repo. These
unit files point at it instead of the old untracked copies
(`~/projects/led_wall`, `~/projects/led-wall`).

```sh
# from the repo root on the wall host
install -m 0644 tools/wall/deploy/led-switchboard.service tools/wall/deploy/led-countdown.service tools/wall/deploy/led-basketball.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now led-switchboard led-countdown
# enable led-basketball only once basketball_gamecast.py is present in tools/wall
```

`WorkingDirectory` assumes the checkout is at
`~/projects/led_panel_remote_control`; adjust it in the units (or set a
symlink) if the host keeps the repo elsewhere. All three read the same
`~/.secrets/led-wall.env` (`LED_SERVER` / `LED_PUBLISH_TOKEN`, or the repo's
`SERVER_URL` / `PUBLISH_TOKEN` names — the tools accept both).

`basketball_gamecast.py` and its `wallkit/logos.py` helper are **not in this
repo yet** (issue #18 covers the logo handling). Until they are moved under
`tools/wall/`, `led-basketball` cannot start from the repo; keep the old
service disabled rather than running the untracked copy.

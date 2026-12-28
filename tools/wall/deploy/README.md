# Systemd units for the generic wall toolkit

This repo is the spec and generic toolkit; `tools/wall/` is the tracked source.
These units are starters for the generic services (`led-switchboard`,
`led-countdown`). Units for other services belong with their implementations,
pointed at `tools/wall/` for `claims.py`, `publish.py` and the switchboard.

```sh
# from the repo root on the wall host
install -m 0644 tools/wall/deploy/led-switchboard.service \
    tools/wall/deploy/led-countdown.service \
    "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now led-switchboard led-countdown
```

`WorkingDirectory` assumes the checkout is at
`~/projects/led_panel_remote_control`; adjust it in the units (or set a
symlink) if the host keeps the repo elsewhere. Both read
`~/.secrets/led-wall.env` (`LED_SERVER` / `LED_PUBLISH_TOKEN`, or the repo's
`SERVER_URL` / `PUBLISH_TOKEN` names — the tools accept both).

The units set `Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin`
because systemd user units do not inherit `~/.local/bin`, where `uv` is
installed on the wall host; without it `ExecStart=/usr/bin/env uv ...` fails
with `uv: No such file or directory` (the old `10-path.conf` drop-in was the
workaround).

Leave `~/.local/state/led-wall/claims/` and `~/.secrets/*.env` in place when
switching a host over.

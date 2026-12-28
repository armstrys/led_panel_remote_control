# Systemd units for the generic wall toolkit

This repo is the spec and generic toolkit; `tools/wall/` is the tracked source.
`led-switchboard.service` is the one generic unit: the switchboard is the sole
assigner regardless of which services are installed. Service units (including
the countdown starter) belong with their implementations and their caller's
`--target`/`--label`/`--level` values; copy and edit the example below for your
service, pointing at `tools/wall/` for `claims.py`, `publish.py` and the
switchboard.

```sh
# from the repo root on the wall host
install -m 0644 tools/wall/deploy/led-switchboard.service \
    "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now led-switchboard
```

Example countdown starter unit (copy + edit `--target`, `--label`, `--level`):

```ini
[Unit]
Description=LED wall countdown publisher
After=network-online.target led-panel-server.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/projects/led_panel_remote_control/tools/wall
EnvironmentFile=%h/.secrets/led-wall.env
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=/usr/bin/env uv run --with httpx --with pillow --with numpy python countdown_loop.py --playlist countdown --target <ISO8601> --label <EVENT> --level 0.6 --interval 10 --hold-ms 5000
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

`WorkingDirectory` assumes the checkout is at
`~/projects/led_panel_remote_control`; adjust it in the units (or set a
symlink) if the host keeps the repo elsewhere. Units read
`~/.secrets/led-wall.env` (`LED_SERVER` / `LED_PUBLISH_TOKEN`, or the repo's
`SERVER_URL` / `PUBLISH_TOKEN` names — the tools accept both).

The units set `Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin`
because systemd user units do not inherit `~/.local/bin`, where `uv` is
installed on the wall host; without it `ExecStart=/usr/bin/env uv ...` fails
with `uv: No such file or directory` (the old `10-path.conf` drop-in was the
workaround).

Leave `~/.local/state/led-wall/claims/` and `~/.secrets/*.env` in place when
switching a host over.

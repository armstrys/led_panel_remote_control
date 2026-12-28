# Systemd units for the wall services

The tracked source of every wall service is `tools/wall/` in this repo. These
unit files point at it instead of the old untracked copies
(`~/projects/led_wall`, `~/projects/led-wall`).

**Cutover status on the wall host:** installed and switched on <date> — run
the steps below and fill in the date so the repo and the host agree. The old
`~/projects/led_wall` and `~/projects/led-wall` code copies are retired by
step 3; `~/.local/state/led-wall/claims/` (state) and `~/.secrets/*.env` are
left alone.

## Installing / moving a host

```sh
# 1. Update the server first; 90/270 and /api/v1/claims must be live.
#    from the repo root on the wall host:
git pull --ff-only
systemctl --user restart led-panel-server
curl -sf http://127.0.0.1:8090/api/v1/claims >/dev/null && echo "server current"

# 2. Install the units from this repo
install -m 0644 tools/wall/deploy/led-switchboard.service \
    tools/wall/deploy/led-countdown.service \
    tools/wall/deploy/led-basketball.service \
    "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now led-switchboard led-countdown led-basketball

# 3. Retire the untracked copies (state and secrets stay)
rm -rf ~/projects/led_wall ~/projects/led-wall
```

`WorkingDirectory` assumes the checkout is at
`~/projects/led_panel_remote_control`; adjust it in the units (or set a
symlink) if the host keeps the repo elsewhere. All three read the same
`~/.secrets/led-wall.env` (`LED_SERVER` / `LED_PUBLISH_TOKEN`, or the repo's
`SERVER_URL` / `PUBLISH_TOKEN` names — the tools accept both).

`led-basketball.service` runs `tools/wall/basketball_gamecast.py` with its local
`logos.py` and `templates/basketball_gamecast.py`. It uses `Restart=on-failure`
because the service exits 0 after holding a final for `--final-hold` (and exits
without claiming if started after the game is already final); `Restart=always`
would bounce the wall every few seconds.

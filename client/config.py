"""Device-side config: settings.toml defaults, overlaid with values pushed to
the board, plus the NVM record that makes a push survive a reboot.

Pure Python (no board imports) so the host tests can exercise it.
"""

import json

PUSHABLE = ("server_url", "device_id", "device_token")
GEOMETRY = (
    "panel_width", "panel_height", "panels_across", "panels_down",
    "panel_rotations", "rotation", "mirror", "max_clip_bytes",
)
# Geometry that can be applied to the running board: the server renders these
# every manifest poll, so no framebuffer rebuild is needed.
LIVE_GEOMETRY = ("panel_rotations", "rotation", "mirror")
# Everything that changes the display buffer or clip allocation needs a reboot.
REBOOT_GEOMETRY = ("panel_width", "panel_height", "panels_across", "panels_down",
                   "max_clip_bytes")
ROTATIONS = (0, 90, 180, 270)
NVM_MAGIC = b"LPC2"
MAX_URL = 200


def _int(env, key, default):
    try:
        return int(env(key, default))
    except (TypeError, ValueError):
        return int(default)


def _bool(env, key, default):
    value = env(key, None)
    if value is None:
        return bool(default)
    return str(value).lower() in ("true", "1", "yes")


def defaults(env):
    """Config as declared in settings.toml."""
    return {
        "server_url": env("SERVER_URL", ""),
        "device_id": env("DEVICE_ID", "panel"),
        "device_token": env("DEVICE_TOKEN", ""),
        "panel_width": _int(env, "PANEL_WIDTH", 64),
        "panel_height": _int(env, "PANEL_HEIGHT", 32),
        "panels_across": _int(env, "PANELS_ACROSS", 1),
        "panels_down": _int(env, "PANELS_DOWN", 1),
        # PANEL_MOUNTING is accepted as the same per-panel axis as PANEL_ROTATIONS
        "panel_rotations": env("PANEL_ROTATIONS", "") or env("PANEL_MOUNTING", ""),
        "rotation": _int(env, "ROTATION", 0),
        "mirror": _bool(env, "MIRROR", False),
        "max_clip_bytes": _int(env, "MAX_CLIP_BYTES", 131072),
    }


def merge(base, saved):
    """settings.toml overlaid with whatever was last pushed to the board."""
    out = dict(base)
    if saved:
        for key in PUSHABLE:
            if saved.get(key):
                out[key] = saved[key]
        for key in GEOMETRY:
            if key in saved and saved[key] is not None:
                out[key] = saved[key]
    return out


def needs_reset(patch):
    """True when a config patch changes the framebuffer or clip buffer size."""
    return any(key in REBOOT_GEOMETRY for key in patch)


def validate(patch):
    """Accept the pushable keys (identity + geometry) with sane values.

    Geometry is persisted and either applied live (rotations/mirror) or after a
    reset (sizes) by the caller. Raises ValueError.
    """
    if not isinstance(patch, dict):
        raise ValueError("body must be a JSON object")
    out = {}
    for key, value in patch.items():
        if key in PUSHABLE:
            if not isinstance(value, str) or not value:
                raise ValueError("%s must be a non-empty string" % key)
            if key == "server_url":
                if not value.startswith(("http://", "https://")):
                    raise ValueError("server_url must start with http:// or https://")
                if len(value) > MAX_URL:
                    raise ValueError("server_url is too long")
            out[key] = value
        elif key in GEOMETRY:
            out[key] = _validate_geometry(key, value)
        else:
            raise ValueError("unknown field %s" % key)
    if not out:
        raise ValueError(
            "nothing to change: send one of %s" % ", ".join(PUSHABLE + GEOMETRY)
        )
    return out


def _validate_geometry(key, value):
    if key == "panel_rotations":
        if not isinstance(value, str):
            raise ValueError("panel_rotations must be a comma list of 0/90/180/270")
        parts = [p.strip() for p in value.split(",") if p.strip() != ""]
        try:
            values = [int(p) for p in parts]
        except ValueError:
            raise ValueError("panel_rotations must be a comma list of 0/90/180/270")
        if any(v not in ROTATIONS for v in values):
            raise ValueError("panel_rotations entries must be 0, 90, 180 or 270")
        return ",".join(str(v) for v in values)
    if key == "rotation":
        if isinstance(value, bool) or not isinstance(value, int) or value not in ROTATIONS:
            raise ValueError("rotation must be 0, 90, 180 or 270")
        return value
    if key == "mirror":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        raise ValueError("mirror must be true or false")
    # sizes and budget are positive integers
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("%s must be a positive integer" % key)
    if key == "max_clip_bytes" and value < 12:
        raise ValueError("max_clip_bytes is too small to hold one frame header")
    if key in ("panel_width", "panel_height") and value > 255:
        raise ValueError("%s must be at most 255" % key)
    return value


def authorized(header, key):
    """True when a config request carries this board's key as a bearer token.

    No key provisioned means no remote config at all: a board that has no
    CONFIG_KEY in settings.toml cannot be moved by anyone on the LAN.
    """
    if not key or not header:
        return False
    return header.strip() == "Bearer " + key


def load_nvm(nvm):
    """The stored push record, or None. Accepts None (boards without NVM)."""
    if not nvm or len(nvm) < len(NVM_MAGIC) + 1:
        return None
    if bytes(nvm[0 : len(NVM_MAGIC)]) != NVM_MAGIC:
        return None
    raw = bytes(nvm[len(NVM_MAGIC) :]).split(b"\x00")[0]
    try:
        record = json.loads(raw)
    except (ValueError, UnicodeError):
        return None
    return record if isinstance(record, dict) else None


def clear_nvm(nvm):
    """Forget the pushed record so settings.toml values win again at boot."""
    if not nvm or len(nvm) < len(NVM_MAGIC):
        return False
    nvm[0 : len(NVM_MAGIC)] = b"\x00" * len(NVM_MAGIC)
    return True


def save_nvm(nvm, record):
    """Persist a push record. False when the board has no usable NVM."""
    if not nvm:
        return False
    raw = json.dumps(record).encode()
    need = len(NVM_MAGIC) + len(raw) + 1
    if need > len(nvm):
        return False
    nvm[0 : len(NVM_MAGIC)] = NVM_MAGIC
    nvm[len(NVM_MAGIC) : len(NVM_MAGIC) + len(raw)] = raw
    nvm[len(NVM_MAGIC) + len(raw)] = 0
    return True

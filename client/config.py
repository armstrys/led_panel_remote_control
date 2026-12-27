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
NVM_MAGIC = b"LPC2"
MAX_URL = 200


def defaults(env):
    """Config as declared in settings.toml."""
    return {
        "server_url": env("SERVER_URL", ""),
        "device_id": env("DEVICE_ID", "panel"),
        "device_token": env("DEVICE_TOKEN", ""),
    }


def merge(base, saved):
    """settings.toml overlaid with whatever was last pushed to the board."""
    out = dict(base)
    if saved:
        for key in PUSHABLE:
            if saved.get(key):
                out[key] = saved[key]
    return out


def validate(patch):
    """Accept only the pushable keys, with sane values. Raises ValueError."""
    if not isinstance(patch, dict):
        raise ValueError("body must be a JSON object")
    out = {}
    for key, value in patch.items():
        if key in GEOMETRY:
            raise ValueError(
                "%s is geometry: it needs a new display buffer, so edit settings.toml"
                % key
            )
        if key not in PUSHABLE:
            raise ValueError("unknown field %s" % key)
        if not isinstance(value, str) or not value:
            raise ValueError("%s must be a non-empty string" % key)
        if key == "server_url":
            if not value.startswith(("http://", "https://")):
                raise ValueError("server_url must start with http:// or https://")
            if len(value) > MAX_URL:
                raise ValueError("server_url is too long")
        out[key] = value
    if not out:
        raise ValueError("nothing to change: send one of %s" % ", ".join(PUSHABLE))
    return out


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

"""Service claims: who wants the wall, and how badly.

A claim is a small JSON file under ~/.local/state/led-wall/claims/ named after
the service. Services *renew* their claim on every tick (TTL); a service that
dies stops renewing and its claim expires on its own. Nothing calls `assign`
except switchboard.py, so two services can never fight over the device.

    claim("gamecast", playlist="gamecast", priority=100, ttl_s=90)

Priority is the whole policy in one number:

    200  a human asked for this right now (a one-off note, a card)
    100  live gamecast (a game in progress)
     80  countdown / date-driven event
     30  ambient (clock, weather, sunrise, uptime)

Ties break on expiry (the claim that lives longer wins), then on name, so the
choice is deterministic and reproducible in a test.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

STATE = Path(os.environ.get("LED_STATE", Path.home() / ".local/state/led-wall"))
CLAIMS = STATE / "claims"


@dataclass(frozen=True)
class Claim:
    name: str
    playlist: str
    priority: int
    expires_at: float
    note: str = ""


def claim(name: str, playlist: str, priority: int, ttl_s: float, note: str = "") -> Claim:
    """Write (or renew) this service's claim. Called every tick by a loop."""
    CLAIMS.mkdir(parents=True, exist_ok=True)
    c = Claim(name, playlist, int(priority), time.time() + ttl_s, note)
    tmp = CLAIMS / f".{name}.tmp"
    tmp.write_text(json.dumps(asdict(c)))
    tmp.replace(CLAIMS / f"{name}.json")  # atomic: a reader never sees half a file
    return c


def withdraw(name: str) -> None:
    """Drop a claim (used when a service knows it is done, e.g. game went final)."""
    try:
        (CLAIMS / f"{name}.json").unlink()
    except FileNotFoundError:
        pass


def load(now: float | None = None) -> list[Claim]:
    """All live claims, expired ones deleted on sight."""
    now = now if now is not None else time.time()
    out: list[Claim] = []
    if not CLAIMS.exists():
        return out
    for path in sorted(CLAIMS.glob("*.json")):
        try:
            c = Claim(**json.loads(path.read_text()))
        except Exception:  # noqa: BLE001 - a bad claim file must not stop the sweep
            path.unlink(missing_ok=True)
            continue
        if c.expires_at <= now:
            path.unlink(missing_ok=True)
            continue
        out.append(c)
    return out


def winner(now: float | None = None) -> Claim | None:
    """The claim the wall should be showing: highest priority, then longest life."""
    live = load(now)
    if not live:
        return None
    return max(live, key=lambda c: (c.priority, c.expires_at, c.name))


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "claim":
        # claim NAME PLAYLIST PRIORITY TTL_S
        print(claim(sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5])))
    elif len(sys.argv) > 1 and sys.argv[1] == "drop":
        withdraw(sys.argv[2])
    else:
        now = time.time()
        for c in sorted(load(now), key=lambda c: -c.priority):
            print(f"{c.priority:4} {c.name:12} {c.playlist:14} {c.expires_at - now:6.0f}s left  {c.note}")
        w = winner(now)
        print("winner:", w.name if w else "(nobody)")

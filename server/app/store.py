import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import numpy as np
from PIL import Image

from .config import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS content(
    id TEXT PRIMARY KEY,
    name TEXT,
    source_hash TEXT NOT NULL,
    frame_count INTEGER NOT NULL,
    base_durations TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlists(name TEXT PRIMARY KEY, items TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assignments(
    target TEXT PRIMARY KEY, playlist TEXT, brightness REAL, fade_ms INTEGER,
    poll_interval_ms INTEGER
);
CREATE TABLE IF NOT EXISTS devices(
    id TEXT PRIMARY KEY, width INTEGER, height INTEGER, rotation INTEGER,
    mirror INTEGER, max_clip_bytes INTEGER, last_seen TEXT,
    panel_width INTEGER, panel_height INTEGER, panel_rotations TEXT
);
CREATE TABLE IF NOT EXISTS variants(
    key TEXT PRIMARY KEY, blob_hash TEXT NOT NULL, meta TEXT NOT NULL,
    last_used TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims(
    name TEXT PRIMARY KEY, playlist TEXT NOT NULL, priority INTEGER NOT NULL,
    expires_at REAL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual'
);
"""


def now_iso(offset_days: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=offset_days)).isoformat(
        timespec="seconds"
    )


class Store:
    def __init__(self, settings: Settings):
        self.s = settings
        self.s.sources_dir.mkdir(parents=True, exist_ok=True)
        self.s.blobs_dir.mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.executescript(SCHEMA)
            for statement in (  # columns added after these tables were first created
                "ALTER TABLE assignments ADD COLUMN fade_ms INTEGER",
                "ALTER TABLE assignments ADD COLUMN poll_interval_ms INTEGER",
                "ALTER TABLE devices ADD COLUMN panel_width INTEGER",
                "ALTER TABLE devices ADD COLUMN panel_height INTEGER",
                "ALTER TABLE devices ADD COLUMN panel_rotations TEXT",
                "ALTER TABLE devices ADD COLUMN migrate_url TEXT",
                "ALTER TABLE claims ADD COLUMN created_at TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE claims ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'",
            ):
                try:
                    con.execute(statement)
                except sqlite3.OperationalError:
                    pass

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.s.db_path)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # ---- content ----

    def source_dir(self, content_id: str):
        d = self.s.sources_dir / content_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def write_frames(self, content_id: str, frames: list[np.ndarray]) -> None:
        d = self.source_dir(content_id)
        for i, rgb in enumerate(frames):
            Image.fromarray(rgb).save(d / f"{i:04d}.png")

    def read_frames(self, content_id: str, frame_count: int) -> list[np.ndarray]:
        d = self.s.sources_dir / content_id
        out = []
        for i in range(frame_count):
            with Image.open(d / f"{i:04d}.png") as im:
                out.append(np.asarray(im.convert("RGB"), dtype=np.uint8))
        return out

    def put_content(self, content_id, name, source_hash, durations) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO content(id, name, source_hash, frame_count, base_durations, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (
                    content_id,
                    name,
                    source_hash,
                    len(durations),
                    json.dumps(durations),
                    now_iso(),
                ),
            )

    def get_content(self, content_id: str) -> dict | None:
        with self._db() as con:
            row = con.execute("SELECT * FROM content WHERE id=?", (content_id,)).fetchone()
        return self._content_row(row) if row else None

    def list_content(self) -> list[dict]:
        with self._db() as con:
            rows = con.execute("SELECT * FROM content ORDER BY created_at").fetchall()
        return [self._content_row(r) for r in rows]

    def delete_content(self, content_id: str) -> None:
        with self._db() as con:
            con.execute("DELETE FROM content WHERE id=?", (content_id,))
            # Stale variant rows keep their blobs alive until GC ages them out (30d).
        d = self.s.sources_dir / content_id
        if d.is_dir():
            for p in d.iterdir():
                p.unlink()
            d.rmdir()

    @staticmethod
    def _content_row(row) -> dict:
        return {
            "id": row["id"],
            "name": row["name"],
            "source_hash": row["source_hash"],
            "frame_count": row["frame_count"],
            "base_durations": json.loads(row["base_durations"]),
            "created_at": row["created_at"],
        }

    # ---- playlists ----

    def put_playlist(self, name: str, items: list[dict]) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO playlists(name, items) VALUES (?,?)"
                " ON CONFLICT(name) DO UPDATE SET items=excluded.items",
                (name, json.dumps(items)),
            )

    def get_playlist(self, name: str) -> list[dict] | None:
        with self._db() as con:
            row = con.execute("SELECT items FROM playlists WHERE name=?", (name,)).fetchone()
        return json.loads(row["items"]) if row else None

    def list_playlists(self) -> list[str]:
        with self._db() as con:
            return [r["name"] for r in con.execute("SELECT name FROM playlists ORDER BY name")]

    def delete_playlist(self, name: str) -> bool:
        with self._db() as con:
            cur = con.execute("DELETE FROM playlists WHERE name=?", (name,))
        return cur.rowcount > 0

    def content_in_use(self, content_id: str) -> list[str]:
        names = []
        for name in self.list_playlists():
            for item in self.get_playlist(name) or []:
                if item.get("content_id") == content_id:
                    names.append(name)
                    break
        return names

    # ---- assignments ----

    def put_assignment(
        self,
        target: str,
        playlist: str | None,
        brightness: float | None,
        fade_ms: int | None,
        poll_interval_ms: int | None = None,
    ) -> dict:
        current = self.get_assignment(target) or {}
        new = {
            "playlist": current.get("playlist"),
            "brightness": current.get("brightness"),
            "fade_ms": current.get("fade_ms"),
            "poll_interval_ms": current.get("poll_interval_ms"),
        }
        if playlist is not None:
            new["playlist"] = playlist
        if brightness is not None:
            new["brightness"] = brightness
        if fade_ms is not None:
            new["fade_ms"] = fade_ms
        if poll_interval_ms is not None:
            new["poll_interval_ms"] = poll_interval_ms
        with self._db() as con:
            con.execute(
                "INSERT INTO assignments(target, playlist, brightness, fade_ms, poll_interval_ms)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(target) DO UPDATE SET playlist=excluded.playlist,"
                " brightness=excluded.brightness, fade_ms=excluded.fade_ms,"
                " poll_interval_ms=excluded.poll_interval_ms",
                (
                    target,
                    new["playlist"],
                    new["brightness"],
                    new["fade_ms"],
                    new["poll_interval_ms"],
                ),
            )
        return new

    def list_assignments(self) -> list[dict]:
        with self._db() as con:
            rows = con.execute("SELECT * FROM assignments ORDER BY target").fetchall()
        return [
            {
                "target": r["target"],
                "playlist": r["playlist"],
                "brightness": r["brightness"],
                "fade_ms": r["fade_ms"],
                "poll_interval_ms": r["poll_interval_ms"],
            }
            for r in rows
        ]

    def delete_assignment(self, target: str) -> bool:
        with self._db() as con:
            cur = con.execute("DELETE FROM assignments WHERE target=?", (target,))
        return cur.rowcount > 0

    def get_assignment(self, target: str) -> dict | None:
        with self._db() as con:
            row = con.execute(
                "SELECT playlist, brightness, fade_ms, poll_interval_ms"
                " FROM assignments WHERE target=?",
                (target,),
            ).fetchone()
        if not row:
            return None
        return {
            "playlist": row["playlist"],
            "brightness": row["brightness"],
            "fade_ms": row["fade_ms"],
            "poll_interval_ms": row["poll_interval_ms"],
        }

    # ---- devices ----

    def upsert_device(self, device_id: str, profile, max_clip_bytes: int) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO devices(id, width, height, rotation, mirror, max_clip_bytes,"
                " last_seen, panel_width, panel_height, panel_rotations)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET width=excluded.width, height=excluded.height,"
                " rotation=excluded.rotation, mirror=excluded.mirror,"
                " max_clip_bytes=excluded.max_clip_bytes, last_seen=excluded.last_seen,"
                # COALESCE: a poll that omits the panel fields (e.g. a bare
                # width/height probe from a tool) must not wipe the stored
                # profile - the board itself always sends them, so they self-heal
                # on its next poll anyway.
                " panel_width=COALESCE(excluded.panel_width, devices.panel_width),"
                " panel_height=COALESCE(excluded.panel_height, devices.panel_height),"
                " panel_rotations=COALESCE(excluded.panel_rotations, devices.panel_rotations)",
                (
                    device_id,
                    profile.width,
                    profile.height,
                    profile.rotation,
                    1 if profile.mirror else 0,
                    max_clip_bytes,
                    now_iso(),
                    profile.panel_width or None,
                    profile.panel_height or None,
                    ",".join(str(r) for r in profile.panel_rotations) or None,
                ),
            )

    def set_migrate(self, device_id: str, server_url: str) -> bool:
        """Queue a one-shot server move for this device; False if it is unknown."""
        with self._db() as con:
            cur = con.execute(
                "UPDATE devices SET migrate_url=? WHERE id=?", (server_url, device_id)
            )
        return cur.rowcount > 0

    def take_migrate(self, device_id: str) -> str | None:
        """Read and clear the queued move: a manifest delivers it exactly once."""
        with self._db() as con:
            row = con.execute(
                "SELECT migrate_url FROM devices WHERE id=?", (device_id,)
            ).fetchone()
            url = row["migrate_url"] if row else None
            if url:
                con.execute(
                    "UPDATE devices SET migrate_url=NULL WHERE id=?", (device_id,)
                )
        return url

    def delete_device(self, device_id: str) -> bool:
        """Drop a device row and its own assignment.

        The assignment goes with it: `device:<id>` can never resolve again
        once the board stops polling under that id, so keeping it would only
        leave an invisible row the UI cannot show or clear.
        """
        with self._db() as con:
            cur = con.execute("DELETE FROM devices WHERE id=?", (device_id,))
            con.execute("DELETE FROM assignments WHERE target=?", (f"device:{device_id}",))
        return cur.rowcount > 0

    def get_device(self, device_id: str) -> dict | None:
        with self._db() as con:
            row = con.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "width": row["width"],
            "height": row["height"],
            "rotation": row["rotation"],
            "mirror": bool(row["mirror"]),
            "max_clip_bytes": row["max_clip_bytes"],
            "panel_width": row["panel_width"],
            "panel_height": row["panel_height"],
            "panel_rotations": row["panel_rotations"],
            "last_seen": row["last_seen"],
        }

    def list_devices(self) -> list[dict]:
        with self._db() as con:
            rows = con.execute("SELECT * FROM devices ORDER BY id").fetchall()
        out = []
        for r in rows:
            override = self.get_assignment(f"device:{r['id']}") or {}
            default = self.get_assignment("default") or {}
            out.append(
                {
                    "id": r["id"],
                    "width": r["width"],
                    "height": r["height"],
                    "rotation": r["rotation"],
                    "mirror": bool(r["mirror"]),
                    "max_clip_bytes": r["max_clip_bytes"],
                    "panel_width": r["panel_width"],
                    "panel_height": r["panel_height"],
                    "panel_rotations": r["panel_rotations"],
                    "last_seen": r["last_seen"],
                    "assignment": override.get("playlist") or default.get("playlist"),
                }
            )
        return out

    # ---- claims ----

    def put_claim(
        self,
        name: str,
        playlist: str,
        priority: int,
        expires_at: float | None,
        note: str = "",
        source: str = "manual",
    ) -> dict:
        with self._db() as con:
            con.execute(
                "INSERT INTO claims(name, playlist, priority, expires_at, note, created_at, source)"
                " VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET playlist=excluded.playlist,"
                " priority=excluded.priority, expires_at=excluded.expires_at,"
                " note=excluded.note, source=excluded.source",
                (name, playlist, int(priority), expires_at, note, now_iso(), source),
            )
            row = con.execute("SELECT * FROM claims WHERE name=?", (name,)).fetchone()
        return self._claim_row(row)

    def list_claims(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        with self._db() as con:
            rows = con.execute("SELECT * FROM claims ORDER BY name").fetchall()
            live = []
            for r in rows:
                if r["expires_at"] is not None and r["expires_at"] <= now:
                    con.execute("DELETE FROM claims WHERE name=?", (r["name"],))
                else:
                    live.append(self._claim_row(r))
        return live

    def delete_claim(self, name: str) -> bool:
        with self._db() as con:
            cur = con.execute("DELETE FROM claims WHERE name=?", (name,))
        return cur.rowcount > 0

    @staticmethod
    def _claim_row(row) -> dict:
        return {
            "name": row["name"],
            "playlist": row["playlist"],
            "priority": row["priority"],
            "expires_at": row["expires_at"],
            "note": row["note"],
            "created_at": row["created_at"],
            "source": row["source"],
        }

    # ---- blobs and variants ----

    def blob_path(self, blob_hash: str):
        return self.s.blobs_dir / f"{blob_hash}.zclip"

    def write_blob(self, blob_hash: str, data: bytes) -> None:
        path = self.blob_path(blob_hash)
        if path.exists():
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def read_blob(self, blob_hash: str) -> bytes | None:
        path = self.blob_path(blob_hash)
        return path.read_bytes() if path.is_file() else None

    def get_variant(self, key: str) -> tuple[str, dict] | None:
        with self._db() as con:
            row = con.execute(
                "SELECT blob_hash, meta FROM variants WHERE key=?", (key,)
            ).fetchone()
            if not row or not self.blob_path(row["blob_hash"]).is_file():
                return None
            con.execute("UPDATE variants SET last_used=? WHERE key=?", (now_iso(), key))
        return row["blob_hash"], json.loads(row["meta"])

    def put_variant(self, key: str, blob_hash: str, meta: dict) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO variants(key, blob_hash, meta, last_used) VALUES (?,?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET blob_hash=excluded.blob_hash,"
                " meta=excluded.meta, last_used=excluded.last_used",
                (key, blob_hash, json.dumps(meta), now_iso()),
            )

    # ---- GC and storage ----

    def gc(self) -> None:
        cutoff = now_iso(-self.s.device_max_age_days)
        with self._db() as con:
            con.execute("DELETE FROM variants WHERE last_used < ?", (cutoff,))
            referenced = {
                r["blob_hash"] for r in con.execute("SELECT DISTINCT blob_hash FROM variants")
            }
            con.execute("DELETE FROM devices WHERE last_seen < ?", (cutoff,))
        grace = time.time() - self.s.gc_grace_seconds
        for path in self.s.blobs_dir.glob("*.zclip"):
            if path.stem not in referenced and path.stat().st_mtime < grace:
                path.unlink()

    def storage_used(self) -> int:
        total = 0
        for d in (self.s.sources_dir, self.s.blobs_dir):
            for path in d.rglob("*"):
                if path.is_file():
                    total += path.stat().st_size
        return total

    def storage_full(self) -> bool:
        return self.storage_used() > self.s.max_storage_bytes

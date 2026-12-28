import hashlib
import hmac
import io
import json
import re
import secrets
import time

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from PIL import Image
from pydantic import BaseModel, Field

from . import ingest, manage, manifest, page, preview, render, zclip
from .config import Settings
from .store import Store

_HASH = re.compile(r"[0-9a-f]{64}")


class PlaylistItem(BaseModel):
    content_id: str
    duration_ms: int | None = Field(default=None, gt=0)


class PlaylistBody(BaseModel):
    items: list[PlaylistItem] = Field(min_length=1)


class MigrateBody(BaseModel):
    server_url: str


class AssignBody(BaseModel):
    playlist: str | None = None
    brightness: float | None = Field(default=None, ge=0.0, le=1.0)
    fade_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    # 500 ms floor: with no clip assigned the client would otherwise poll in a
    # tight loop
    poll_interval_ms: int | None = Field(default=None, ge=500, le=3_600_000)


class ClaimBody(BaseModel):
    playlist: str = Field(min_length=1)
    priority: int = Field(default=100, ge=0, le=10_000)
    # None = a human override that does not expire
    ttl_s: float | None = Field(default=None, gt=0)
    note: str = ""
    source: str = "manual"


def _strip_etag(value: str) -> str:
    value = value.strip()
    if value.startswith("W/"):
        value = value[2:].strip()
    return value.strip('"').strip()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(settings)
    store.gc()

    app = FastAPI(title="LED Panel Server", version="0.1.0")
    app.state.settings = settings
    app.state.store = store

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request, exc):
        # One string, not FastAPI's list of dicts: agents parse this.
        detail = "; ".join(
            f"{'.'.join(str(p) for p in e.get('loc', []))}: {e.get('msg')}"
            for e in exc.errors()
        )
        return JSONResponse(status_code=422, content={"detail": detail})

    def _token(authorization: str | None = Header(default=None)) -> str:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="missing bearer token")
        return authorization.split(None, 1)[1].strip()

    def _is_publish(token: str) -> bool:
        return any(hmac.compare_digest(token, key) for key in settings.all_publish_tokens)

    def require_device(token: str = Depends(_token)) -> None:
        if not (hmac.compare_digest(token, settings.device_token) or _is_publish(token)):
            raise HTTPException(status_code=403, detail="token lacks device scope")

    def require_publish(token: str = Depends(_token)) -> None:
        if not _is_publish(token):
            raise HTTPException(status_code=403, detail="token lacks publish scope")

    def _ensure_storage() -> None:
        if not store.storage_full():
            return
        store.gc()
        if store.storage_full():
            raise HTTPException(
                status_code=413,
                detail=f"storage limit {settings.max_storage_bytes} bytes reached",
            )

    def _profile(width, height, rotation, mirror, panel_width, panel_height, panel_rotations):
        if (panel_width is None) != (panel_height is None):
            raise HTTPException(
                status_code=400,
                detail="panel_width and panel_height must be given together",
            )
        if panel_width is None:
            if panel_rotations:
                raise HTTPException(
                    status_code=400, detail="panel_rotations requires panel_width/panel_height"
                )
            return render.Profile(width, height, rotation, bool(mirror))
        if width % panel_width or height % panel_height:
            raise HTTPException(
                status_code=400,
                detail=f"{width}x{height} is not a whole number of {panel_width}x{panel_height} panels",
            )
        count = (width // panel_width) * (height // panel_height)
        if panel_rotations is None:
            values = (0,) * count
        else:
            try:
                values = tuple(int(v) for v in panel_rotations.split(",") if v != "")
            except ValueError:
                raise HTTPException(
                    status_code=400, detail="panel_rotations must be 0, 90, 180 or 270 values"
                )
            if len(values) != count:
                raise HTTPException(
                    status_code=400,
                    detail=f"panel_rotations needs {count} entries for {count} panels, got {len(values)}",
                )
            if any(v not in (0, 90, 180, 270) for v in values):
                raise HTTPException(
                    status_code=400, detail="panel_rotations values must be 0, 90, 180 or 270"
                )
        profile = render.Profile(
            width, height, rotation, bool(mirror), panel_width, panel_height, values
        )
        try:
            render.panel_layout(profile)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return profile

    # ---- health ----

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    # ---- device ----

    @app.get("/api/v1/device/{device_id}/manifest", dependencies=[Depends(require_device)])
    def get_manifest(
        device_id: str,
        width: int = Query(ge=1, le=255),
        height: int = Query(ge=1, le=255),
        rotation: int = Query(default=0),
        mirror: int = Query(default=0),
        panel_width: int | None = Query(default=None, ge=1, le=255),
        panel_height: int | None = Query(default=None, ge=1, le=255),
        panel_rotations: str | None = Query(default=None),
        panel_mounting: str | None = Query(default=None),
        max_clip_bytes: int | None = Query(default=None, ge=12),
        if_none_match: str | None = Header(default=None, alias="If-None-Match"),
    ):
        if settings.allowed_devices and device_id not in settings.allowed_devices:
            # Keeps unknown or fat-fingered boards from registering themselves.
            raise HTTPException(
                status_code=403,
                detail=f"device {device_id} is not in ALLOWED_DEVICES",
            )
        if rotation not in (0, 90, 180, 270):
            raise HTTPException(status_code=400, detail="rotation must be 0, 90, 180 or 270")
        if mirror not in (0, 1):
            raise HTTPException(status_code=400, detail="mirror must be 0 or 1")
        if panel_rotations is None:
            panel_rotations = panel_mounting
        profile = _profile(width, height, rotation, mirror, panel_width, panel_height, panel_rotations)
        budget = min(max_clip_bytes or settings.max_clip_bytes, settings.max_clip_bytes)
        store.upsert_device(device_id, profile, budget)
        body = manifest.build(
            store, settings, device_id, profile, budget, store.take_migrate(device_id)
        )
        etag = f'"{body["version"]}"'
        if if_none_match and _strip_etag(if_none_match) == body["version"]:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(content=body, headers={"ETag": etag})

    @app.post("/api/v1/devices/{device_id}/migrate", dependencies=[Depends(require_publish)])
    def post_migrate(device_id: str, body: MigrateBody):
        """Point a board at another server: it applies this on its next poll.

        The move authority lives here, next to the publish token, instead of on
        an open LAN port on the board. Delivered once, in the manifest; the
        board saves it to NVM and clears its ETag.
        """
        url = body.server_url.strip()
        if not url.startswith(("http://", "https://")) or len(url) > 200:
            raise HTTPException(
                status_code=400, detail="server_url must be http(s):// and at most 200 chars"
            )
        if not store.set_migrate(device_id, url):
            raise HTTPException(status_code=404, detail=f"device {device_id} has never polled")
        return {"device_id": device_id, "server_url": url}

    @app.get("/api/v1/assets/{name}", dependencies=[Depends(require_device)])
    def get_asset(name: str):
        blob_hash = name[: -len(".zclip")] if name.endswith(".zclip") else ""
        if not _HASH.fullmatch(blob_hash):
            raise HTTPException(status_code=404, detail="asset not found")
        data = store.read_blob(blob_hash)
        if data is None:
            raise HTTPException(status_code=404, detail="asset not found")
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Cache-Control": "immutable"},
        )

    # ---- preview: what a wall should be showing ----
    #
    # These are deliberately unauthenticated. A token over plaintext HTTP buys
    # no confidentiality, and this data is already on a lit wall in the room;
    # requiring a publish (write-scope) key to *look* was worse than the risk.
    # Keep this surface read-only and never add device tokens, assignments or
    # content management to it. Same footing as the board's /config endpoint.

    def _preview_device(device_id: str) -> dict:
        device = store.get_device(device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="unknown device")
        return device

    @app.get("/", response_class=HTMLResponse)
    def index_page():
        return HTMLResponse(page.index_shell())

    @app.get("/preview/{device_id}", response_class=HTMLResponse)
    def preview_page(device_id: str):
        _preview_device(device_id)
        return HTMLResponse(page.device_shell(device_id))

    @app.get("/manage", response_class=HTMLResponse)
    def manage_page():
        """The human dashboard. Reads load from the public read-only API; a
        publish key is asked for only to edit and kept in sessionStorage."""
        return HTMLResponse(manage.manage_shell())

    @app.get("/api/v1/preview/devices")
    def preview_devices():
        """Public device list for the preview and manage pages: read-only
        geometry, liveness and budget, and nothing writable."""
        out = []
        for d in store.list_devices():
            _, _, _, poll_interval_ms = manifest.resolve(store, settings, d["id"])
            out.append(
                {
                    "id": d["id"],
                    "width": d["width"],
                    "height": d["height"],
                    "panel_width": d["panel_width"],
                    "panel_height": d["panel_height"],
                    "panel_rotations": d["panel_rotations"],
                    "rotation": d["rotation"],
                    "mirror": d["mirror"],
                    "last_seen": d["last_seen"],
                    "assignment": d["assignment"],
                    "online": preview.is_online(d["last_seen"], poll_interval_ms),
                    "poll_interval_ms": poll_interval_ms,
                    "max_clip_bytes": d["max_clip_bytes"],
                }
            )
        return out

    @app.get("/api/v1/device/{device_id}/preview")
    def preview_json(device_id: str):
        return preview.payload(store, settings, _preview_device(device_id))

    @app.get("/api/v1/device/{device_id}/preview.png")
    def preview_png(device_id: str, frame: int = Query(default=0, ge=0)):
        try:
            data, clip = preview.png(store, settings, _preview_device(device_id), frame)
        except LookupError:
            raise HTTPException(status_code=404, detail="no assignment")
        return Response(
            content=data,
            media_type="image/png",
            headers={"Cache-Control": "no-store", "X-Clip-Hash": clip["hash"]},
        )

    @app.get("/api/v1/device/{device_id}/preview.gif")
    def preview_gif(device_id: str):
        try:
            data, clip = preview.gif(store, settings, _preview_device(device_id))
        except LookupError:
            raise HTTPException(status_code=404, detail="no assignment")
        return Response(
            content=data,
            media_type="image/gif",
            headers={"Cache-Control": "no-store", "X-Clip-Hash": clip["hash"]},
        )

    # ---- publisher: content ----

    @app.post("/api/v1/content", status_code=201, dependencies=[Depends(require_publish)])
    async def post_content(file: UploadFile = File(...), name: str | None = Form(default=None)):
        data = await file.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"upload exceeds {settings.max_upload_bytes} bytes",
            )
        try:
            frames, durations = ingest.decode(
                data, settings.max_zip_entries, settings.max_extracted_bytes
            )
        except ingest.IngestError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        _ensure_storage()
        content_id = secrets.token_hex(8)
        source_hash = hashlib.sha256(
            b"".join(f.tobytes() for f in frames) + json.dumps(durations).encode()
        ).hexdigest()
        store.write_frames(content_id, frames)
        store.put_content(
            content_id, name or file.filename or content_id, source_hash, durations
        )
        store.gc()
        row = store.get_content(content_id)
        return {
            "id": content_id,
            "name": row["name"],
            "frame_count": row["frame_count"],
            "created_at": row["created_at"],
        }

    @app.get("/api/v1/content")
    def list_content():
        return [
            {k: c[k] for k in ("id", "name", "frame_count", "created_at")}
            for c in store.list_content()
        ]

    @app.get("/api/v1/content/{content_id}", dependencies=[Depends(require_publish)])
    def get_content(content_id: str):
        content = store.get_content(content_id)
        if not content:
            raise HTTPException(status_code=404, detail="content not found")
        return {k: content[k] for k in ("id", "name", "frame_count", "created_at")} | {
            "base_durations_ms": content["base_durations"]
        }

    @app.get("/api/v1/content/{content_id}/thumb.png")
    def content_thumb(content_id: str):
        """Frame 0 of a content row, for the manage page's list."""
        content = store.get_content(content_id)
        if not content:
            raise HTTPException(status_code=404, detail="content not found")
        frames = store.read_frames(content_id, 1)
        if not frames:
            raise HTTPException(status_code=404, detail="content has no frames")
        buf = io.BytesIO()
        Image.fromarray(frames[0]).save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.delete("/api/v1/content/{content_id}", dependencies=[Depends(require_publish)])
    def delete_content(
        content_id: str,
        force: bool = Query(default=False),
        remove_from_playlists: bool = Query(default=False),
    ):
        if not store.get_content(content_id):
            raise HTTPException(status_code=404, detail="content not found")
        used_by = store.content_in_use(content_id)
        if used_by and not force and not remove_from_playlists:
            raise HTTPException(
                status_code=409,
                detail=f"content is used by playlists: {', '.join(used_by)}; pass force=true",
            )
        removed: list[str] = []
        if used_by and remove_from_playlists:
            for playlist_name in used_by:
                items = store.get_playlist(playlist_name) or []
                store.put_playlist(
                    playlist_name,
                    [i for i in items if i.get("content_id") != content_id],
                )
            removed = used_by
        store.delete_content(content_id)
        store.gc()
        return {
            "deleted": content_id,
            "orphaned_playlists": used_by if (force and not remove_from_playlists) else [],
            "removed_from_playlists": removed,
        }

    # ---- publisher: playlists ----

    def _playlist_warnings(name: str, items: list[PlaylistItem]) -> list[str]:
        total_frames = 0
        for item in items:
            content = store.get_content(item.content_id)
            if content:
                total_frames += content["frame_count"]
        warnings = []
        for device in store.list_devices():
            if device.get("assignment") != name:
                continue
            budget = zclip.frames_fitting(
                device["max_clip_bytes"], device["width"], device["height"]
            )
            if total_frames > budget:
                warnings.append(
                    f"device {device['id']} holds {budget} frames at "
                    f"{device['width']}x{device['height']}; playlist has {total_frames}"
                )
        return warnings

    @app.put("/api/v1/playlists/{name}", dependencies=[Depends(require_publish)])
    def put_playlist(name: str, body: PlaylistBody):
        for item in body.items:
            if not store.get_content(item.content_id):
                raise HTTPException(
                    status_code=400, detail=f"unknown content_id {item.content_id}"
                )
        warnings = _playlist_warnings(name, body.items)
        store.put_playlist(name, [i.model_dump() for i in body.items])
        store.gc()
        return {"name": name, "items": len(body.items), "warnings": warnings}

    @app.get("/api/v1/playlists")
    def list_playlists():
        return [
            {"name": name, "items": store.get_playlist(name)} for name in store.list_playlists()
        ]

    @app.delete("/api/v1/playlists/{name}", dependencies=[Depends(require_publish)])
    def delete_playlist(name: str):
        if not store.delete_playlist(name):
            raise HTTPException(status_code=404, detail="playlist not found")
        store.gc()
        return {"deleted": name}

    # ---- publisher: assignments and devices ----

    @app.put("/api/v1/assign/{target}", dependencies=[Depends(require_publish)])
    def put_assign(target: str, body: AssignBody):
        if target != "default" and not (target.startswith("device:") and len(target) > 7):
            raise HTTPException(status_code=400, detail="target must be default or device:{id}")
        if body.playlist is not None and store.get_playlist(body.playlist) is None:
            raise HTTPException(status_code=400, detail=f"unknown playlist {body.playlist}")
        result = store.put_assignment(
            target,
            body.playlist,
            body.brightness,
            body.fade_ms,
            body.poll_interval_ms,
        )
        store.gc()
        return {"target": target, **result}

    @app.get("/api/v1/devices", dependencies=[Depends(require_publish)])
    def list_devices():
        return store.list_devices()

    @app.delete("/api/v1/devices/{device_id}", dependencies=[Depends(require_publish)])
    def delete_device(device_id: str):
        if not store.delete_device(device_id):
            raise HTTPException(status_code=404, detail=f"device {device_id} not found")
        store.gc()
        return {"deleted": device_id}

    @app.get("/api/v1/assignments")
    def list_assignments():
        return store.list_assignments()

    @app.delete("/api/v1/assign/{target}", dependencies=[Depends(require_publish)])
    def delete_assignment(target: str):
        if not store.delete_assignment(target):
            raise HTTPException(status_code=404, detail=f"no assignment for {target}")
        store.gc()
        return {"deleted": target}

    # ---- claims: who wants the wall ----

    @app.get("/api/v1/claims")
    def list_claims():
        """Public read-only list of live claims; the manage page uses it too."""
        return store.list_claims()

    @app.put("/api/v1/claims/{name}", dependencies=[Depends(require_publish)])
    def put_claim(name: str, body: ClaimBody):
        expires_at = None if body.ttl_s is None else time.time() + body.ttl_s
        return store.put_claim(
            name, body.playlist, body.priority, expires_at, body.note, body.source
        )

    @app.delete("/api/v1/claims/{name}", dependencies=[Depends(require_publish)])
    def delete_claim(name: str):
        if not store.delete_claim(name):
            raise HTTPException(status_code=404, detail=f"no claim named {name}")
        return {"deleted": name}

    return app


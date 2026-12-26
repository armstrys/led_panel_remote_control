import os
from dataclasses import dataclass
from pathlib import Path


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("/data")
    publish_token: str = ""
    publish_tokens: tuple[str, ...] = ()
    allowed_devices: tuple[str, ...] = ()
    device_token: str = ""
    max_clip_bytes: int = 131072
    device_max_age_days: int = 30
    max_storage_bytes: int = 512 * 1024 * 1024
    brightness: float = 1.0
    fade_ms: int = 0
    poll_interval_ms: int = 2000
    max_upload_bytes: int = 10 * 1024 * 1024
    max_zip_entries: int = 500
    max_extracted_bytes: int = 50 * 1024 * 1024
    gc_grace_seconds: int = 3600

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(
            data_dir=Path(e("DATA_DIR", "/data")),
            publish_token=e("PUBLISH_TOKEN", ""),
            publish_tokens=_csv(e("PUBLISH_TOKENS", "")),
            allowed_devices=_csv(e("ALLOWED_DEVICES", "")),
            device_token=e("DEVICE_TOKEN", ""),
            max_clip_bytes=int(e("MAX_CLIP_BYTES", 131072)),
            device_max_age_days=int(e("DEVICE_MAX_AGE_DAYS", 30)),
            max_storage_bytes=int(e("MAX_STORAGE_BYTES", 512 * 1024 * 1024)),
            brightness=float(e("BRIGHTNESS", 1.0)),
            fade_ms=int(e("FADE_MS", 0)),
            poll_interval_ms=int(e("POLL_INTERVAL_MS", 2000)),
        )

    def validate(self) -> None:
        # Tokens are the only thing standing between the LAN and the panel.
        if not (self.publish_token or self.publish_tokens) or not self.device_token:
            raise RuntimeError(
                "set DEVICE_TOKEN and at least one of PUBLISH_TOKEN / PUBLISH_TOKENS"
            )
        if not 0.0 <= self.brightness <= 1.0:
            raise RuntimeError("BRIGHTNESS must be within 0.0-1.0")
        if self.fade_ms < 0:
            raise RuntimeError("FADE_MS must not be negative")
        if self.max_clip_bytes < 12:
            raise RuntimeError("MAX_CLIP_BYTES is too small to hold one frame header")

    @property
    def all_publish_tokens(self) -> tuple[str, ...]:
        """Every key allowed to publish: PUBLISH_TOKEN plus PUBLISH_TOKENS."""
        return (((self.publish_token,) if self.publish_token else ()) + self.publish_tokens)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "data.db"

    @property
    def sources_dir(self) -> Path:
        return self.data_dir / "sources"

    @property
    def blobs_dir(self) -> Path:
        return self.data_dir / "blobs"

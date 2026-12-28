"""Application configuration and filesystem paths.

All user-editable provider settings live in the database (settings table);
this module only holds process-level configuration from environment variables.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Literal

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


def platform_default_font() -> str:
    """Return a sensible CJK subtitle font name for the current platform."""

    if sys.platform.startswith("win"):
        return "Microsoft YaHei"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def _write_secret_file(path: Path) -> str:
    """Create a 0600 secret file and return its content."""

    path.parent.mkdir(parents=True, exist_ok=True)
    value = Fernet.generate_key().decode("ascii")
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another process (API/worker) may have created the file but not yet
        # flushed its content; briefly wait for a non-empty key.
        for _ in range(100):
            existing = path.read_text(encoding="utf-8").strip()
            if existing:
                return existing
            time.sleep(0.01)
        raise ValueError("secret.key exists but is empty; remove it or set VIDTRANS_SECRET_KEY") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value)
        handle.flush()
        os.fsync(handle.fileno())
    return value


class Settings(BaseSettings):
    """Process-level settings.

    Environment variables use the ``VIDTRANS_`` prefix. Paths are resolved
    relative to the process working directory, which keeps the same code
    working on Windows, macOS and Linux.
    """

    model_config = SettingsConfigDict(
        env_prefix="VIDTRANS_",
        env_file=".env",
        env_nested_delimiter="__",
        extra="ignore",
    )

    data_dir: Path = Path("data")
    database_url: str | None = None
    secret_key: SecretStr | None = None
    require_secret_key: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)
    auth_password_hash: SecretStr | None = None
    trust_proxy_auth: bool = False
    allow_insecure_bind: bool = False
    log_level: str = "INFO"
    environment: Literal["development", "production"] = "development"
    web_dist_dir: Path | None = None
    max_duration_s: int = Field(default=4 * 3600, ge=60)
    max_upload_bytes: int = Field(default=20 * 1024**3, ge=1)
    max_tts_duration_s: int = Field(default=7200, ge=60)
    ffmpeg_bin: str | None = None
    ffprobe_bin: str | None = None
    # Design-doc env names (`VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE`); `_BIN`
    # remains accepted as an alias from earlier scaffolding.
    ffmpeg: str | None = None
    ffprobe: str | None = None
    # Directory containing bundled ffmpeg/ffprobe binaries (desktop builds set
    # this to `<resources>/ffmpeg`; managed installs still take precedence).
    bundled_dir: Path | None = None
    ass_font: str | None = None
    worker_poll_interval_s: float = Field(default=1.0, gt=0)
    heartbeat_interval_s: float = Field(default=5.0, gt=0)
    stale_after_s: float = Field(default=180.0, gt=0)
    default_tts_max_tempo: float = Field(default=1.5, ge=1.0, le=2.0)
    default_tts_mix_original_volume: float = Field(default=0.15, ge=0.0, le=1.0)
    default_tts_overlap_warn_ms: int = Field(default=200, ge=0, le=2000)

    @model_validator(mode="after")
    def _validate_auth_binding(self) -> Settings:
        """Refuse unsafe non-loopback binds unless explicitly opted in."""

        loopback = self.host in {"127.0.0.1", "localhost", "::1"}
        if not loopback and not self.auth_password_hash and not (
            self.trust_proxy_auth or self.allow_insecure_bind
        ):
            raise ValueError(
                "Binding a non-loopback address requires VIDTRANS_AUTH_PASSWORD_HASH, "
                "VIDTRANS_TRUST_PROXY_AUTH=true, or VIDTRANS_ALLOW_INSECURE_BIND=true"
            )
        return self

    @property
    def data_path(self) -> Path:
        """Expanded data directory."""

        return self.data_dir.expanduser().resolve()

    @property
    def work_dir(self) -> Path:
        return self.data_path / "work"

    @property
    def output_dir(self) -> Path:
        return self.data_path / "output"

    @property
    def models_dir(self) -> Path:
        return self.data_path / "models"

    @property
    def cache_dir(self) -> Path:
        return self.data_path / "cache"

    @property
    def tts_cache_dir(self) -> Path:
        return self.cache_dir / "tts"

    @property
    def logs_dir(self) -> Path:
        return self.data_path / "logs"

    @property
    def database_path(self) -> Path:
        return self.data_path / "vidtrans.db"

    @property
    def sqlalchemy_url(self) -> str:
        """Return the SQLAlchemy URL, defaulting to the data directory SQLite file."""

        if self.database_url:
            return self.database_url
        return URL.create("sqlite", database=str(self.database_path)).render_as_string(
            hide_password=False
        )

    def ensure_dirs(self) -> None:
        """Create runtime directories if they do not exist."""

        for path in (
            self.data_path,
            self.work_dir,
            self.output_dir,
            self.models_dir,
            self.cache_dir,
            self.tts_cache_dir,
            self.logs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def resolve_secret_key(self) -> str:
        """Return the Fernet key, creating data/secret.key when needed."""

        if self.secret_key and self.secret_key.get_secret_value():
            return self.secret_key.get_secret_value()
        path = self.data_path / "secret.key"
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
        if self.require_secret_key:
            raise ValueError(
                "VIDTRANS_SECRET_KEY is required when VIDTRANS_REQUIRE_SECRET_KEY=true"
            )
        return _write_secret_file(path)

    def resolve_binary(self, name: str, configured: str | None) -> str | None:
        """Resolve ffmpeg/ffprobe honoring explicit config then runtime resolver.

        The runtime resolver checks the managed active version, bundled
        directory, PATH and source-checkout fallback in that order.  The import
        is lazy to avoid a circular dependency with :mod:`vidtrans.config`.
        """

        if configured:
            return configured
        from vidtrans.runtime.resolver import resolve_tool

        resolved = resolve_tool(name, self)
        return resolved.path if resolved.ok else None

    @property
    def ffmpeg_path(self) -> str | None:
        return self.resolve_binary("ffmpeg", self.ffmpeg_bin or self.ffmpeg)

    @property
    def ffprobe_path(self) -> str | None:
        return self.resolve_binary("ffprobe", self.ffprobe_bin or self.ffprobe)

    @property
    def font_name(self) -> str:
        return self.ass_font or platform_default_font()


def load_settings(**overrides: Any) -> Settings:
    """Load settings from environment and optional keyword overrides."""

    return Settings(**overrides)

"""WebDAV upload provider built on webdav4."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from webdav4.client import Client, ResourceAlreadyExists

from vidtrans.domain.errors import ConfigError, TaskCancelled, UploadError
from vidtrans.domain.filenames import sanitize_remote_dir
from vidtrans.providers.upload.base import (
    CancelCheck,
    ProgressCallback,
    ProgressTracker,
    UploadResult,
    check_cancelled,
    join_remote_path,
    redact_secrets,
    require_upload_file,
    safe_filename,
    safe_remote_dir,
    validate_http_url,
)


@dataclass(frozen=True, slots=True)
class WebDavConfig:
    """Configuration for a WebDAV endpoint.

    ``username`` and ``password`` are excluded from ``repr`` and passed to
    webdav4 as httpx auth credentials (Basic or Digest handled by the library).
    """

    base_url: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    root_path: str = ""


def validate_webdav_config(config: WebDavConfig) -> str:
    """Validate WebDAV fields and return the normalised base URL."""
    base_url = validate_http_url(config.base_url, field_name="base_url", backend="WebDAV")
    if not str(config.username or "").strip():
        raise ConfigError("WebDAV 配置缺少 username")
    if not str(config.password or "").strip():
        raise ConfigError("WebDAV 配置缺少 password")
    try:
        sanitize_remote_dir(config.root_path or "")
    except ValueError as exc:
        raise ConfigError(
            "WebDAV 的 root_path 不合法，不能包含路径穿越或控制字符", detail=str(exc)
        ) from None
    return base_url


class WebDavUploader:
    """Upload files to a WebDAV server with directory creation and progress."""

    def __init__(self, config: WebDavConfig, *, client: Any | None = None) -> None:
        """Validate config, normalise root path and build (or inject) the client."""
        self._config = config
        self._base_url = validate_webdav_config(config)
        self._root_path = sanitize_remote_dir(config.root_path or "")
        self._client = (
            client
            if client is not None
            else Client(self._base_url, auth=(config.username, config.password))
        )

    def _ensure_remote_dir(self, directory: str) -> None:
        """Create each directory level, tolerating already-existing collections."""
        current = ""
        for segment in directory.split("/"):
            if not segment:
                continue
            current = f"{current}/{segment}" if current else segment
            try:
                self._client.mkdir(current)
            except ResourceAlreadyExists:
                continue

    def _upload_error(self, exc: Exception) -> UploadError:
        """Build a redacted UploadError for a WebDAV failure."""
        detail = redact_secrets(
            f"{type(exc).__name__}: {exc}",
            (self._config.password, self._config.username),
        )
        return UploadError("WebDAV 上传失败", detail=detail)

    def upload(
        self,
        local_path: Path,
        remote_dir: str,
        name: str,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> UploadResult:
        """Upload local_path to ``base_url/root_path/remote_dir/name``."""
        started = time.monotonic()
        check_cancelled(is_cancelled)
        source = Path(local_path)
        total = require_upload_file(source)
        directory = safe_remote_dir(remote_dir)
        target_dir = join_remote_path(self._root_path, directory)
        target_path = join_remote_path(target_dir, safe_filename(name))
        tracker = ProgressTracker(total, on_progress)
        tracker.start()

        def report(transferred: int) -> None:
            """Forward chunk byte counts from webdav4 after checking cancellation."""
            check_cancelled(is_cancelled)
            tracker.advance(transferred)

        try:
            if target_dir:
                self._ensure_remote_dir(target_dir)
            check_cancelled(is_cancelled)
            with source.open("rb") as handle:
                self._client.upload_fileobj(
                    handle,
                    target_path,
                    overwrite=True,
                    callback=report,
                    size=total,
                )
        except TaskCancelled:
            raise
        except Exception as exc:
            if is_cancelled():
                raise TaskCancelled("上传已取消") from None
            raise self._upload_error(exc) from None
        tracker.finish()
        return UploadResult(
            backend="webdav",
            location=f"{self._base_url.rstrip('/')}/{target_path}",
            size_bytes=total,
            elapsed_s=time.monotonic() - started,
        )

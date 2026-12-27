"""Shared upload provider contracts and helpers."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

from vidtrans.domain.errors import ConfigError, TaskCancelled, UploadError
from vidtrans.domain.filenames import sanitize_filename, sanitize_remote_dir

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

_URL_USERINFO = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)[^/\s@]+@")


@dataclass(frozen=True, slots=True)
class UploadResult:
    """Outcome of one completed upload."""

    backend: str
    location: str
    size_bytes: int
    elapsed_s: float


@runtime_checkable
class Uploader(Protocol):
    """Unified interface implemented by every upload backend."""

    def upload(
        self,
        local_path: Path,
        remote_dir: str,
        name: str,
        on_progress: Callable[[int, int], None],
        is_cancelled: Callable[[], bool],
    ) -> UploadResult: ...


class ProgressTracker:
    """Report monotonic byte progress that always ends at the total size."""

    def __init__(self, total_bytes: int, on_progress: ProgressCallback) -> None:
        """Create a tracker for a payload of total_bytes bytes."""
        self._total = max(total_bytes, 0)
        self._done = 0
        self._on_progress = on_progress
        self._last: tuple[int, int] | None = None

    def start(self) -> None:
        """Emit the initial zero-progress event."""
        self._emit()

    def advance(self, bytes_count: int) -> None:
        """Advance by bytes_count (clamped to total) and emit progress."""
        if bytes_count > 0:
            self._done = min(self._total, self._done + bytes_count)
        self._emit()

    def finish(self) -> None:
        """Force and emit the final progress event at the total size."""
        self._done = self._total
        self._emit()

    def _emit(self) -> None:
        """Deliver progress only when the reported pair changed."""
        current = (self._done, self._total)
        if current != self._last:
            self._last = current
            self._on_progress(*current)


def safe_remote_dir(remote_dir: str) -> str:
    """Normalise a remote directory and map invalid paths to UploadError."""
    try:
        return sanitize_remote_dir(remote_dir)
    except ValueError as exc:
        raise UploadError("远程目录不合法，不能包含路径穿越或控制字符", detail=str(exc)) from None


def safe_filename(name: str) -> str:
    """Sanitise a remote file name with the shared cross-platform rules."""
    return sanitize_filename(name)


def join_remote_path(*parts: str) -> str:
    """Join POSIX path segments without duplicate or leading slashes."""
    cleaned = [part.strip("/") for part in parts if part and part.strip("/")]
    return "/".join(cleaned)


def require_upload_file(local_path: Path) -> int:
    """Return the size of an existing regular file or raise UploadError."""
    path = Path(local_path)
    if not path.is_file():
        raise UploadError("待上传文件不存在或不是普通文件", detail=str(path))
    try:
        return path.stat().st_size
    except OSError as exc:
        raise UploadError("待上传文件无法读取", detail=f"{type(exc).__name__}: {exc}") from None


def check_cancelled(is_cancelled: CancelCheck) -> None:
    """Raise TaskCancelled when the caller requested cancellation."""
    if is_cancelled():
        raise TaskCancelled("上传已取消")


def redact_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Replace credential material in text before it is exposed in errors."""
    redacted = text
    for secret in sorted({value for value in secrets if value}, key=len, reverse=True):
        redacted = redacted.replace(secret, "***")
    return _URL_USERINFO.sub(lambda match: f"{match.group('scheme')}***@", redacted)


def validate_http_url(url: str, *, field_name: str, backend: str) -> str:
    """Validate an HTTP(S) URL and reject embedded credentials."""
    value = (url or "").strip()
    if not value:
        raise ConfigError(f"{backend} 配置缺少 {field_name}")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise ConfigError(f"{backend} 的 {field_name} 不合法", detail=str(exc)) from None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ConfigError(f"{backend} 的 {field_name} 必须是 http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ConfigError(f"{backend} 的 {field_name} 不能包含用户名或密码，请使用独立的凭据字段")
    return value

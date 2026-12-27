"""Local-directory upload provider."""

from __future__ import annotations

import os
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from vidtrans.domain.errors import ConfigError, TaskCancelled, UploadError
from vidtrans.providers.upload.base import (
    CancelCheck,
    ProgressCallback,
    ProgressTracker,
    UploadResult,
    check_cancelled,
    require_upload_file,
    safe_filename,
    safe_remote_dir,
)

_DEFAULT_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class LocalConfig:
    """Configuration for the local-directory uploader."""

    root: Path


def validate_local_config(config: LocalConfig) -> None:
    """Reject a local upload root that cannot be used as a directory."""
    root = Path(config.root)
    if not str(root).strip():
        raise ConfigError("本地上传配置缺少 root")
    if root.exists() and not root.is_dir():
        raise ConfigError("本地上传根目录不是目录", detail=str(root))


class LocalUploader:
    """Copy a local artifact into a configured root directory atomically."""

    def __init__(self, config: LocalConfig, *, chunk_size: int = _DEFAULT_CHUNK_SIZE) -> None:
        """Validate the config and prepare the copy chunk size."""
        validate_local_config(config)
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        self._config = config
        self._root = Path(config.root)
        self._chunk_size = chunk_size

    def upload(
        self,
        local_path: Path,
        remote_dir: str,
        name: str,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> UploadResult:
        """Copy local_path to root/remote_dir/name via a ``.part`` file and rename."""
        started = time.monotonic()
        check_cancelled(is_cancelled)
        source = Path(local_path)
        total = require_upload_file(source)
        directory = safe_remote_dir(remote_dir)
        safe_name = safe_filename(name)
        root = self._root.resolve()
        if root.exists() and not root.is_dir():
            raise UploadError("本地上传根目录不是目录", detail=str(root))
        target = (root / directory / safe_name).resolve()
        if not target.is_relative_to(root):
            raise UploadError("目标路径超出本地上传根目录", detail=str(target))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise UploadError(
                "无法创建本地输出目录", detail=f"{type(exc).__name__}: {exc}"
            ) from None
        part = target.with_name(f"{target.name}.part")
        if part.is_symlink():
            raise UploadError("拒绝写入符号链接临时文件", detail=str(part))
        tracker = ProgressTracker(total, on_progress)
        tracker.start()
        committed = False
        try:
            try:
                with source.open("rb") as source_handle, part.open("wb") as part_handle:
                    while True:
                        check_cancelled(is_cancelled)
                        chunk = source_handle.read(self._chunk_size)
                        if not chunk:
                            break
                        part_handle.write(chunk)
                        tracker.advance(len(chunk))
                    part_handle.flush()
                    os.fsync(part_handle.fileno())
                check_cancelled(is_cancelled)
                os.replace(part, target)
                committed = True
            except TaskCancelled:
                raise
            except OSError as exc:
                raise UploadError(
                    "本地文件写入失败", detail=f"{type(exc).__name__}: {exc}"
                ) from None
            tracker.finish()
        finally:
            if not committed:
                with suppress(OSError):
                    part.unlink(missing_ok=True)
        return UploadResult(
            backend="local",
            location=str(target),
            size_bytes=total,
            elapsed_s=time.monotonic() - started,
        )

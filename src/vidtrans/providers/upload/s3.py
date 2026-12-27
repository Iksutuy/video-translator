"""S3-compatible upload provider built on boto3."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config as BotocoreConfig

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

_MULTIPART_THRESHOLD = 8 * 1024 * 1024
_MULTIPART_CHUNKSIZE = 8 * 1024 * 1024
_MAX_CONCURRENCY = 4


@dataclass(frozen=True, slots=True)
class S3Config:
    """Configuration for an S3-compatible bucket.

    ``access_key`` and ``secret_key`` are excluded from ``repr`` so credentials
    do not leak into logs or error reports.
    """

    endpoint_url: str | None
    region: str | None
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    bucket: str
    prefix: str = ""
    path_style: bool = False


def validate_s3_config(config: S3Config) -> None:
    """Validate required S3 fields and the optional prefix/endpoint."""
    if not str(config.access_key or "").strip():
        raise ConfigError("S3 配置缺少 access_key")
    if not str(config.secret_key or "").strip():
        raise ConfigError("S3 配置缺少 secret_key")
    if not str(config.bucket or "").strip():
        raise ConfigError("S3 配置缺少 bucket")
    if config.endpoint_url is not None and config.endpoint_url.strip():
        validate_http_url(config.endpoint_url, field_name="endpoint_url", backend="S3")
    if config.region is not None and not config.region.strip():
        raise ConfigError("S3 的 region 不能为空字符串")
    try:
        sanitize_remote_dir(config.prefix or "")
    except ValueError as exc:
        raise ConfigError(
            "S3 的 prefix 不合法，不能包含路径穿越或控制字符", detail=str(exc)
        ) from None


class S3Uploader:
    """Upload files to an S3-compatible bucket with progress reporting."""

    def __init__(
        self,
        config: S3Config,
        *,
        client: Any | None = None,
        transfer_config: TransferConfig | None = None,
    ) -> None:
        """Validate config, build (or inject) the boto3 client and transfer config."""
        validate_s3_config(config)
        self._config = config
        self._prefix = sanitize_remote_dir(config.prefix or "")
        self._transfer_config = transfer_config or TransferConfig(
            multipart_threshold=_MULTIPART_THRESHOLD,
            multipart_chunksize=_MULTIPART_CHUNKSIZE,
            max_concurrency=_MAX_CONCURRENCY,
        )
        self._client = client if client is not None else self._create_client()

    def _create_client(self) -> Any:
        """Create a boto3 S3 client for the configured endpoint and credentials."""
        client_config = BotocoreConfig(
            s3={"addressing_style": "path" if self._config.path_style else "auto"}
        )
        endpoint_url = (
            self._config.endpoint_url.strip()
            if self._config.endpoint_url and self._config.endpoint_url.strip()
            else None
        )
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=self._config.region,
            aws_access_key_id=self._config.access_key,
            aws_secret_access_key=self._config.secret_key,
            config=client_config,
        )

    def _upload_error(self, exc: Exception) -> UploadError:
        """Build a redacted UploadError for a client failure."""
        detail = redact_secrets(
            f"{type(exc).__name__}: {exc}",
            (self._config.secret_key, self._config.access_key),
        )
        return UploadError("S3 上传失败", detail=detail)

    def upload(
        self,
        local_path: Path,
        remote_dir: str,
        name: str,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> UploadResult:
        """Upload local_path to ``s3://bucket/prefix/remote_dir/name``."""
        started = time.monotonic()
        check_cancelled(is_cancelled)
        source = Path(local_path)
        total = require_upload_file(source)
        directory = safe_remote_dir(remote_dir)
        key = join_remote_path(self._prefix, directory, safe_filename(name))
        tracker = ProgressTracker(total, on_progress)
        tracker.start()

        def report(transferred: int) -> None:
            """Forward boto3's incremental byte counts after checking cancellation."""
            check_cancelled(is_cancelled)
            tracker.advance(transferred)

        try:
            self._client.upload_file(
                Filename=str(source),
                Bucket=self._config.bucket,
                Key=key,
                Callback=report,
                Config=self._transfer_config,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            if is_cancelled():
                raise TaskCancelled("上传已取消") from None
            raise self._upload_error(exc) from None
        tracker.finish()
        return UploadResult(
            backend="s3",
            location=f"s3://{self._config.bucket}/{key}",
            size_bytes=total,
            elapsed_s=time.monotonic() - started,
        )

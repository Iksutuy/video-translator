"""Factory that selects an upload provider from a typed configuration."""

from __future__ import annotations

from vidtrans.domain.errors import ConfigError
from vidtrans.providers.upload.base import Uploader
from vidtrans.providers.upload.local import LocalConfig, LocalUploader
from vidtrans.providers.upload.s3 import S3Config, S3Uploader
from vidtrans.providers.upload.webdav import WebDavConfig, WebDavUploader

__all__ = [
    "LocalConfig",
    "LocalUploader",
    "S3Config",
    "S3Uploader",
    "Uploader",
    "WebDavConfig",
    "WebDavUploader",
    "build_uploader",
]


def build_uploader(config: object) -> Uploader:
    """Build an uploader for a LocalConfig, S3Config or WebDavConfig.

    Each uploader validates its own configuration and raises ConfigError when
    required fields are missing or invalid. Unknown configuration types are
    rejected instead of falling back silently.
    """
    if isinstance(config, LocalConfig):
        return LocalUploader(config)
    if isinstance(config, S3Config):
        return S3Uploader(config)
    if isinstance(config, WebDavConfig):
        return WebDavUploader(config)
    raise ConfigError(
        "不支持的上传配置类型",
        detail=f"expected LocalConfig, S3Config or WebDavConfig, got {type(config).__name__}",
    )

"""Tests for the upload provider factory."""

from __future__ import annotations

from pathlib import Path

import pytest

import vidtrans.providers.upload.factory as factory_module
import vidtrans.providers.upload.s3 as s3_module
import vidtrans.providers.upload.webdav as webdav_module
from vidtrans.domain.errors import ConfigError
from vidtrans.providers.upload.base import Uploader
from vidtrans.providers.upload.local import LocalConfig, LocalUploader
from vidtrans.providers.upload.s3 import S3Config, S3Uploader
from vidtrans.providers.upload.webdav import WebDavConfig, WebDavUploader


def _s3_config(
    *,
    endpoint_url: str | None = "https://s3.example.com",
    region: str | None = "us-east-1",
    access_key: str = "access-key",
    secret_key: str = "secret-key",
    bucket: str = "bucket",
    prefix: str = "",
    path_style: bool = False,
) -> S3Config:
    return S3Config(
        endpoint_url=endpoint_url,
        region=region,
        access_key=access_key,
        secret_key=secret_key,
        bucket=bucket,
        prefix=prefix,
        path_style=path_style,
    )


def test_build_local_uploader(tmp_path: Path) -> None:
    uploader = factory_module.build_uploader(LocalConfig(root=tmp_path))

    assert isinstance(uploader, LocalUploader)
    assert isinstance(uploader, Uploader)


def test_build_s3_uploader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s3_module.boto3, "client", lambda *args, **kwargs: object())

    uploader = factory_module.build_uploader(_s3_config())

    assert isinstance(uploader, S3Uploader)


def test_build_webdav_uploader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webdav_module, "Client", lambda *args, **kwargs: object())

    uploader = factory_module.build_uploader(
        WebDavConfig(base_url="https://dav.example.com", username="user", password="pass")
    )

    assert isinstance(uploader, WebDavUploader)


@pytest.mark.parametrize("config", [object(), {"backend": "local"}, "local", None])
def test_build_uploader_rejects_unknown_config(config: object) -> None:
    with pytest.raises(ConfigError):
        factory_module.build_uploader(config)


@pytest.mark.parametrize(
    "config",
    [
        _s3_config(access_key=""),
        _s3_config(access_key="   "),
        _s3_config(secret_key=""),
        _s3_config(bucket=""),
        _s3_config(endpoint_url="minio:9000"),
        _s3_config(prefix="../escape"),
    ],
)
def test_build_uploader_rejects_incomplete_s3_config(config: S3Config) -> None:
    with pytest.raises(ConfigError):
        factory_module.build_uploader(config)


@pytest.mark.parametrize(
    "config",
    [
        WebDavConfig(base_url="", username="user", password="pass"),
        WebDavConfig(base_url="https://dav.example.com", username="", password="pass"),
        WebDavConfig(base_url="https://dav.example.com", username="user", password=""),
        WebDavConfig(base_url="ftp://dav.example.com", username="user", password="pass"),
        WebDavConfig(
            base_url="https://dav.example.com",
            username="user",
            password="pass",
            root_path="../escape",
        ),
    ],
)
def test_build_uploader_rejects_incomplete_webdav_config(config: WebDavConfig) -> None:
    with pytest.raises(ConfigError):
        factory_module.build_uploader(config)


def test_build_uploader_rejects_blank_local_root() -> None:
    with pytest.raises(ConfigError):
        factory_module.build_uploader(LocalConfig(root=Path("   ")))


def test_build_uploader_rejects_local_root_that_is_a_file(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.write_text("not a directory")

    with pytest.raises(ConfigError):
        factory_module.build_uploader(LocalConfig(root=root))


def test_factory_reexports_config_types() -> None:
    assert factory_module.LocalConfig is LocalConfig
    assert factory_module.S3Config is S3Config
    assert factory_module.WebDavConfig is WebDavConfig

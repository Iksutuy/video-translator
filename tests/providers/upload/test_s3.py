"""Tests for the S3-compatible uploader (fake boto3 client, no network)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from boto3.s3.transfer import TransferConfig
from botocore.config import Config as BotocoreConfig

import vidtrans.providers.upload.s3 as s3_module
from vidtrans.domain.errors import ConfigError, TaskCancelled, UploadError
from vidtrans.providers.upload.s3 import S3Config, S3Uploader


class FakeS3Client:
    """In-memory stand-in for a boto3 S3 client."""

    def __init__(
        self,
        *,
        chunk_size: int = 4,
        error: Exception | None = None,
        wrap_callback_errors: bool = False,
    ) -> None:
        self.chunk_size = chunk_size
        self.error = error
        self.wrap_callback_errors = wrap_callback_errors
        self.calls: list[dict[str, object]] = []

    def upload_file(
        self,
        Filename: str,
        Bucket: str,
        Key: str,
        ExtraArgs: dict[str, object] | None = None,
        Callback: Callable[[int], None] | None = None,
        Config: object | None = None,
    ) -> None:
        self.calls.append(
            {
                "Filename": Filename,
                "Bucket": Bucket,
                "Key": Key,
                "ExtraArgs": ExtraArgs,
                "Callback": Callback,
                "Config": Config,
            }
        )
        data = Path(Filename).read_bytes()
        if self.error is not None:
            raise self.error
        if Callback is None:
            return
        for offset in range(0, len(data), self.chunk_size):
            try:
                Callback(min(self.chunk_size, len(data) - offset))
            except TaskCancelled as exc:
                if self.wrap_callback_errors:
                    raise RuntimeError("upload aborted") from exc
                raise


def _config(
    *,
    endpoint_url: str | None = "https://s3.example.com",
    region: str | None = "us-east-1",
    access_key: str = "AKIAEXAMPLEKEY",
    secret_key: str = "super-secret-value",
    bucket: str = "bucket",
    prefix: str = "videos",
    path_style: bool = True,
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


def _noop_progress(_done: int, _total: int) -> None:
    return None


def _never_cancelled() -> bool:
    return False


def test_upload_calls_upload_file_with_prefix_sanitized_name_and_progress(
    tmp_path: Path,
) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"0123456789")
    client = FakeS3Client(chunk_size=4)
    uploader = S3Uploader(_config(prefix=" videos/ "), client=client)
    events: list[tuple[int, int]] = []

    result = uploader.upload(
        source,
        "2026-12-27",
        "CON.mp4",
        lambda done, total: events.append((done, total)),
        _never_cancelled,
    )

    call = client.calls[0]
    assert call["Filename"] == str(source)
    assert call["Bucket"] == "bucket"
    assert call["Key"] == "videos/2026-12-27/_CON.mp4"
    assert isinstance(call["Config"], TransferConfig)
    assert result.backend == "s3"
    assert result.location == "s3://bucket/videos/2026-12-27/_CON.mp4"
    assert result.size_bytes == 10
    assert result.elapsed_s >= 0
    assert events[0] == (0, 10)
    assert events[-1] == (10, 10)
    assert [done for done, _ in events] == sorted(done for done, _ in events)
    assert all(total == 10 for _, total in events)


@pytest.mark.parametrize(
    ("prefix", "remote_dir", "expected_key"),
    [
        ("", "", "clip.mp4"),
        ("videos", "", "videos/clip.mp4"),
        ("/videos/", "2026-12-27", "videos/2026-12-27/clip.mp4"),
        ("", "a\\b/./c", "a/b/c/clip.mp4"),
    ],
)
def test_upload_builds_remote_key(
    tmp_path: Path, prefix: str, remote_dir: str, expected_key: str
) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeS3Client()
    uploader = S3Uploader(_config(prefix=prefix), client=client)

    result = uploader.upload(source, remote_dir, "clip.mp4", _noop_progress, _never_cancelled)

    assert client.calls[0]["Key"] == expected_key
    assert result.location == f"s3://bucket/{expected_key}"


def test_client_is_built_with_endpoint_region_credentials_and_path_style(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    sentinel = FakeS3Client()

    def fake_boto_client(service_name: str, **kwargs: object) -> FakeS3Client:
        captured["service_name"] = service_name
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(s3_module.boto3, "client", fake_boto_client)
    S3Uploader(
        _config(
            endpoint_url="https://minio.example.com",
            region="auto",
            access_key="AKIATEST",
            secret_key="secret-test",
            path_style=True,
        )
    )

    assert captured["service_name"] == "s3"
    assert captured["endpoint_url"] == "https://minio.example.com"
    assert captured["region_name"] == "auto"
    assert captured["aws_access_key_id"] == "AKIATEST"
    assert captured["aws_secret_access_key"] == "secret-test"
    client_config = captured["config"]
    assert isinstance(client_config, BotocoreConfig)
    assert client_config.s3["addressing_style"] == "path"


def test_client_accepts_missing_endpoint_and_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_boto_client(service_name: str, **kwargs: object) -> FakeS3Client:
        captured.update(kwargs)
        return FakeS3Client()

    monkeypatch.setattr(s3_module.boto3, "client", fake_boto_client)
    S3Uploader(_config(endpoint_url=None, region=None))

    assert captured["endpoint_url"] is None
    assert captured["region_name"] is None


@pytest.mark.parametrize(("path_style", "expected"), [(True, "path"), (False, "auto")])
def test_client_addressing_style_follows_path_style(
    monkeypatch: pytest.MonkeyPatch, path_style: bool, expected: str
) -> None:
    captured: dict[str, object] = {}

    def fake_boto_client(service_name: str, **kwargs: object) -> FakeS3Client:
        captured.update(kwargs)
        return FakeS3Client()

    monkeypatch.setattr(s3_module.boto3, "client", fake_boto_client)
    S3Uploader(_config(path_style=path_style))

    client_config = captured["config"]
    assert isinstance(client_config, BotocoreConfig)
    assert client_config.s3["addressing_style"] == expected


def test_default_transfer_config_is_multipart_capable(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeS3Client()
    uploader = S3Uploader(_config(), client=client)

    uploader.upload(source, "", "clip.mp4", _noop_progress, _never_cancelled)

    transfer_config = client.calls[0]["Config"]
    assert isinstance(transfer_config, TransferConfig)
    assert transfer_config.multipart_threshold > 0
    assert transfer_config.multipart_chunksize > 0


def test_injected_transfer_config_is_passed_through(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeS3Client()
    custom = TransferConfig(multipart_threshold=5 * 1024 * 1024, max_concurrency=2)
    uploader = S3Uploader(_config(), client=client, transfer_config=custom)

    uploader.upload(source, "", "clip.mp4", _noop_progress, _never_cancelled)

    assert client.calls[0]["Config"] is custom


def test_upload_failure_maps_to_upload_error_without_credentials(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    access_key = "AKIAEXAMPLECREDENTIAL"
    secret_key = "very-secret-value-123"
    client = FakeS3Client(
        error=RuntimeError(f"AccessDenied for key {access_key} with secret {secret_key}")
    )
    uploader = S3Uploader(_config(access_key=access_key, secret_key=secret_key), client=client)

    with pytest.raises(UploadError) as excinfo:
        uploader.upload(source, "", "clip.mp4", _noop_progress, _never_cancelled)

    error = excinfo.value
    rendered = f"{error} {error.detail!r} {error!r} {error.to_dict()!r}"
    assert access_key not in rendered
    assert secret_key not in rendered
    assert "AccessDenied" in (error.detail or "")
    assert error.code == "upload_error"


def test_config_repr_hides_credentials() -> None:
    config = _config(access_key="AKIAEXAMPLECREDENTIAL", secret_key="very-secret-value-123")

    text = repr(config)

    assert "AKIAEXAMPLECREDENTIAL" not in text
    assert "very-secret-value-123" not in text
    assert "bucket" in text


def test_cancel_mid_upload_raises_task_cancelled(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x" * 20)
    client = FakeS3Client(chunk_size=4)
    uploader = S3Uploader(_config(), client=client)
    events: list[tuple[int, int]] = []

    with pytest.raises(TaskCancelled):
        uploader.upload(
            source,
            "",
            "clip.mp4",
            lambda done, total: events.append((done, total)),
            lambda: len(events) >= 2,
        )

    assert events
    assert client.calls


def test_cancel_is_detected_when_client_wraps_callback_exception(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x" * 20)
    client = FakeS3Client(chunk_size=4, wrap_callback_errors=True)
    uploader = S3Uploader(_config(), client=client)
    events: list[tuple[int, int]] = []

    with pytest.raises(TaskCancelled):
        uploader.upload(
            source,
            "",
            "clip.mp4",
            lambda done, total: events.append((done, total)),
            lambda: len(events) >= 2,
        )


def test_cancel_before_start_does_not_call_client(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeS3Client()
    uploader = S3Uploader(_config(), client=client)

    with pytest.raises(TaskCancelled):
        uploader.upload(source, "", "clip.mp4", _noop_progress, lambda: True)

    assert client.calls == []


def test_upload_rejects_remote_dir_traversal(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeS3Client()
    uploader = S3Uploader(_config(), client=client)

    with pytest.raises(UploadError):
        uploader.upload(source, "../evil", "clip.mp4", _noop_progress, _never_cancelled)

    assert client.calls == []


def test_upload_missing_source_raises_upload_error(tmp_path: Path) -> None:
    client = FakeS3Client()
    uploader = S3Uploader(_config(), client=client)

    with pytest.raises(UploadError):
        uploader.upload(
            tmp_path / "missing.mp4", "", "clip.mp4", _noop_progress, _never_cancelled
        )

    assert client.calls == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"bucket": ""},
        {"bucket": "   "},
        {"access_key": ""},
        {"secret_key": "  "},
        {"endpoint_url": "minio:9000"},
        {"region": "   "},
        {"prefix": "../escape"},
        {"prefix": "bad\x00prefix"},
    ],
)
def test_config_validation_rejects_invalid_values(overrides: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        S3Uploader(_config(**overrides), client=FakeS3Client())

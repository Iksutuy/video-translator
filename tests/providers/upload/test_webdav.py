"""Tests for the WebDAV uploader (fake webdav4 client, no network)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

import pytest
from webdav4.client import ForbiddenOperation, ResourceAlreadyExists

import vidtrans.providers.upload.webdav as webdav_module
from vidtrans.domain.errors import ConfigError, TaskCancelled, UploadError
from vidtrans.providers.upload.webdav import WebDavConfig, WebDavUploader


class FakeWebDavClient:
    """Minimal in-memory stand-in for ``webdav4.client.Client``."""

    def __init__(
        self,
        *,
        existing_dirs: set[str] | None = None,
        chunk_size: int = 4,
        mkdir_error: Exception | None = None,
        upload_error: Exception | None = None,
        wrap_callback_errors: bool = False,
    ) -> None:
        self.existing_dirs = set(existing_dirs or set())
        self.chunk_size = chunk_size
        self.mkdir_error = mkdir_error
        self.upload_error = upload_error
        self.wrap_callback_errors = wrap_callback_errors
        self.mkdir_calls: list[str] = []
        self.uploads: list[dict[str, object]] = []

    def mkdir(self, path: str) -> None:
        self.mkdir_calls.append(path)
        if self.mkdir_error is not None:
            raise self.mkdir_error
        if path in self.existing_dirs:
            raise ResourceAlreadyExists(path)
        self.existing_dirs.add(path)

    def upload_fileobj(
        self,
        file_obj: BinaryIO,
        to_path: str,
        overwrite: bool = False,
        callback: Callable[[int], None] | None = None,
        chunk_size: int | None = None,
        size: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.uploads.append(
            {
                "name": getattr(file_obj, "name", None),
                "to_path": to_path,
                "overwrite": overwrite,
                "callback": callback,
                "chunk_size": chunk_size,
                "size": size,
                "headers": headers,
            }
        )
        if self.upload_error is not None:
            raise self.upload_error
        data = file_obj.read()
        if callback is None:
            return
        for offset in range(0, len(data), self.chunk_size):
            try:
                callback(min(self.chunk_size, len(data) - offset))
            except TaskCancelled as exc:
                if self.wrap_callback_errors:
                    raise RuntimeError("upload aborted") from exc
                raise


def _config(
    *,
    base_url: str = "https://dav.example.com/dav",
    username: str = "alice",
    password: str = "secret-password",
    root_path: str = "uploads",
) -> WebDavConfig:
    return WebDavConfig(
        base_url=base_url,
        username=username,
        password=password,
        root_path=root_path,
    )


def _noop_progress(_done: int, _total: int) -> None:
    return None


def _never_cancelled() -> bool:
    return False


def test_upload_creates_directories_and_uploads_file(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"0123456789")
    client = FakeWebDavClient(chunk_size=4)
    uploader = WebDavUploader(_config(), client=client)
    events: list[tuple[int, int]] = []

    result = uploader.upload(
        source,
        "2026-12-27",
        "clip.mp4",
        lambda done, total: events.append((done, total)),
        _never_cancelled,
    )

    assert client.mkdir_calls == ["uploads", "uploads/2026-12-27"]
    upload = client.uploads[0]
    assert upload["to_path"] == "uploads/2026-12-27/clip.mp4"
    assert upload["overwrite"] is True
    assert upload["size"] == 10
    assert Path(str(upload["name"])) == source
    assert result.backend == "webdav"
    assert result.location == "https://dav.example.com/dav/uploads/2026-12-27/clip.mp4"
    assert result.size_bytes == 10
    assert result.elapsed_s >= 0
    assert events[0] == (0, 10)
    assert events[-1] == (10, 10)
    assert [done for done, _ in events] == sorted(done for done, _ in events)
    assert all(total == 10 for _, total in events)


def test_upload_tolerates_existing_directories(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeWebDavClient(existing_dirs={"uploads", "uploads/2026-12-27"})
    uploader = WebDavUploader(_config(), client=client)

    uploader.upload(source, "2026-12-27", "clip.mp4", _noop_progress, _never_cancelled)

    assert client.mkdir_calls == ["uploads", "uploads/2026-12-27"]
    assert client.uploads[0]["to_path"] == "uploads/2026-12-27/clip.mp4"


def test_upload_without_remote_dir_skips_mkdir(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeWebDavClient()
    uploader = WebDavUploader(_config(root_path=""), client=client)

    result = uploader.upload(source, "", "clip.mp4", _noop_progress, _never_cancelled)

    assert client.mkdir_calls == []
    assert client.uploads[0]["to_path"] == "clip.mp4"
    assert result.location == "https://dav.example.com/dav/clip.mp4"


def test_upload_sanitizes_remote_name(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeWebDavClient()
    uploader = WebDavUploader(_config(), client=client)

    uploader.upload(source, "2026", "CON.mp4", _noop_progress, _never_cancelled)

    assert client.uploads[0]["to_path"] == "uploads/2026/_CON.mp4"


def test_default_client_is_created_with_base_url_and_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: dict[str, object] = {}

    class FakeClientClass:
        def __init__(
            self, base_url: str, *, auth: tuple[str, str] | None = None, **kwargs: object
        ) -> None:
            created["base_url"] = base_url
            created["auth"] = auth
            created["kwargs"] = kwargs

    monkeypatch.setattr(webdav_module, "Client", FakeClientClass)

    WebDavUploader(
        _config(
            base_url="https://dav.example.com/dav/",
            username="alice",
            password="secret-password",
        )
    )

    assert created == {
        "base_url": "https://dav.example.com/dav/",
        "auth": ("alice", "secret-password"),
        "kwargs": {},
    }


def test_upload_auth_failure_maps_to_upload_error_without_credentials(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    username = "alice"
    password = "secret-password"
    client = FakeWebDavClient(
        upload_error=RuntimeError(f"401 Unauthorized for {username}:{password}")
    )
    uploader = WebDavUploader(_config(username=username, password=password), client=client)

    with pytest.raises(UploadError) as excinfo:
        uploader.upload(source, "2026", "clip.mp4", _noop_progress, _never_cancelled)

    error = excinfo.value
    rendered = f"{error} {error.detail!r} {error!r} {error.to_dict()!r}"
    assert password not in rendered
    assert username not in rendered
    assert "401" in (error.detail or "")
    assert error.code == "upload_error"


def test_mkdir_failure_maps_to_upload_error(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeWebDavClient(mkdir_error=ForbiddenOperation("forbidden"))
    uploader = WebDavUploader(_config(), client=client)

    with pytest.raises(UploadError):
        uploader.upload(source, "2026", "clip.mp4", _noop_progress, _never_cancelled)

    assert client.uploads == []


def test_cancel_mid_upload_raises_task_cancelled(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x" * 20)
    client = FakeWebDavClient(chunk_size=4)
    uploader = WebDavUploader(_config(), client=client)
    events: list[tuple[int, int]] = []

    with pytest.raises(TaskCancelled):
        uploader.upload(
            source,
            "2026",
            "clip.mp4",
            lambda done, total: events.append((done, total)),
            lambda: len(events) >= 2,
        )

    assert events
    assert client.uploads


def test_cancel_is_detected_when_client_wraps_callback_exception(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x" * 20)
    client = FakeWebDavClient(chunk_size=4, wrap_callback_errors=True)
    uploader = WebDavUploader(_config(), client=client)
    events: list[tuple[int, int]] = []

    with pytest.raises(TaskCancelled):
        uploader.upload(
            source,
            "2026",
            "clip.mp4",
            lambda done, total: events.append((done, total)),
            lambda: len(events) >= 2,
        )


def test_cancel_before_start_does_not_touch_client(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeWebDavClient()
    uploader = WebDavUploader(_config(), client=client)

    with pytest.raises(TaskCancelled):
        uploader.upload(source, "2026", "clip.mp4", _noop_progress, lambda: True)

    assert client.mkdir_calls == []
    assert client.uploads == []


def test_upload_rejects_remote_dir_traversal(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"data")
    client = FakeWebDavClient()
    uploader = WebDavUploader(_config(), client=client)

    with pytest.raises(UploadError):
        uploader.upload(source, "../evil", "clip.mp4", _noop_progress, _never_cancelled)

    assert client.mkdir_calls == []
    assert client.uploads == []


def test_upload_missing_source_raises_upload_error(tmp_path: Path) -> None:
    client = FakeWebDavClient()
    uploader = WebDavUploader(_config(), client=client)

    with pytest.raises(UploadError):
        uploader.upload(
            tmp_path / "missing.mp4", "2026", "clip.mp4", _noop_progress, _never_cancelled
        )

    assert client.uploads == []


def test_config_repr_hides_credentials() -> None:
    config = _config(username="alice", password="secret-password")

    text = repr(config)

    assert "secret-password" not in text
    assert "alice" not in text
    assert "https://dav.example.com/dav" in text


@pytest.mark.parametrize(
    "overrides",
    [
        {"base_url": ""},
        {"base_url": "ftp://dav.example.com"},
        {"base_url": "https://alice:secret@dav.example.com"},
        {"username": ""},
        {"password": ""},
        {"root_path": "../escape"},
        {"root_path": "bad\x00path"},
    ],
)
def test_config_validation_rejects_invalid_values(overrides: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        WebDavUploader(_config(**overrides), client=FakeWebDavClient())

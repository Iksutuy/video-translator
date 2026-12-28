"""Managed subtitle font download and registration tests (no network)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from vidtrans.config import Settings
from vidtrans.domain.errors import DownloadError
from vidtrans.runtime import catalog, fonts

FONT_PAYLOAD = b"OTTO-fake-font-payload" * 16


def _font_spec(payload: bytes = FONT_PAYLOAD) -> catalog.FontSpec:
    return catalog.FontSpec(
        name="NotoSansCJKsc-Regular.otf",
        family="Noto Sans CJK SC",
        url="https://raw.githubusercontent.com/notofonts/noto-cjk/test/NotoSansCJKsc-Regular.otf",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        license="OFL-1.1",
    )


class FakeFontHttp:
    """Serve one pinned font payload via an httpx mock transport."""

    def __init__(self, payload: bytes = FONT_PAYLOAD, *, delay_s: float = 0.0) -> None:
        self.payload = payload
        self.delay_s = delay_s
        self.requests: list[str] = []
        self._lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        with self._lock:
            self.requests.append(url)
        if self.delay_s:
            time.sleep(self.delay_s)
        return httpx.Response(200, content=self.payload)

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler), follow_redirects=False
        )


@pytest.fixture()
def pinned_font(monkeypatch: pytest.MonkeyPatch) -> catalog.FontSpec:
    spec = _font_spec()
    monkeypatch.setattr(catalog, "MANAGED_FONT", spec)
    return spec


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", secret_key="test")


def test_managed_font_paths(tmp_path: Path, pinned_font: catalog.FontSpec) -> None:
    settings = _settings(tmp_path)

    assert fonts.managed_fonts_dir(settings) == settings.data_path / "fonts"
    assert fonts.installed_font_path(settings) == (
        settings.data_path / "fonts" / pinned_font.name
    )


def test_download_managed_font_verifies_and_writes_marker(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp()

    with http.client() as client:
        path = fonts.download_managed_font(settings, client=client)

    assert path == fonts.installed_font_path(settings)
    assert path.read_bytes() == FONT_PAYLOAD
    assert http.requests == [pinned_font.url]
    marker = json.loads((settings.data_path / "fonts" / ".complete.json").read_text())
    assert marker["name"] == pinned_font.name
    assert marker["family"] == pinned_font.family
    assert marker["sha256"] == pinned_font.sha256
    assert marker["size_bytes"] == pinned_font.size_bytes
    assert marker["license"] == pinned_font.license
    assert marker["installed_at"]
    leftovers = [
        item.name
        for item in (settings.data_path / "fonts").iterdir()
        if item.name.startswith(".staging-")
    ]
    assert leftovers == []


def test_download_managed_font_is_idempotent(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp()
    with http.client() as client:
        first = fonts.download_managed_font(settings, client=client)
        second = fonts.download_managed_font(settings, client=client)

    assert first == second
    assert http.requests == [pinned_font.url]


def test_download_managed_font_replaces_corrupted_file(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    fonts_dir = fonts.managed_fonts_dir(settings)
    fonts_dir.mkdir(parents=True)
    fonts.installed_font_path(settings).write_bytes(b"corrupted")
    (fonts_dir / ".complete.json").write_text("{}", encoding="utf-8")
    http = FakeFontHttp()

    with http.client() as client:
        path = fonts.download_managed_font(settings, client=client)

    assert path.read_bytes() == FONT_PAYLOAD
    assert http.requests == [pinned_font.url]


def test_download_managed_font_hash_mismatch_raises_and_leaves_no_artifacts(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp(b"wrong bytes")

    with http.client() as client, pytest.raises(DownloadError):
        fonts.download_managed_font(settings, client=client)

    fonts_dir = fonts.managed_fonts_dir(settings)
    assert not fonts.installed_font_path(settings).exists()
    assert not (fonts_dir / ".complete.json").exists()
    assert [item.name for item in fonts_dir.iterdir() if item.name.startswith(".staging-")] == []


def test_download_managed_font_serializes_concurrent_repairs(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp(delay_s=0.05)
    results: list[Path] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            with http.client() as client:
                results.append(fonts.download_managed_font(settings, client=client))
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(results) == 3
    assert all(item == fonts.installed_font_path(settings) for item in results)
    assert http.requests == [pinned_font.url]


def test_download_managed_font_wraps_filesystem_errors(
    tmp_path: Path, pinned_font: catalog.FontSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp()

    def fail_replace(src: Any, dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(fonts.os, "replace", fail_replace)
    with http.client() as client, pytest.raises(DownloadError):
        fonts.download_managed_font(settings, client=client)
    assert not fonts.installed_font_path(settings).exists()


def test_validate_managed_font_reports_valid_install(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp()
    with http.client() as client:
        fonts.download_managed_font(settings, client=client)

    assert fonts.validate_managed_font(settings) == (True, "")


def test_validate_managed_font_rejects_corruption_and_missing_manifest(
    tmp_path: Path, pinned_font: catalog.FontSpec
) -> None:
    settings = _settings(tmp_path)
    http = FakeFontHttp()
    with http.client() as client:
        fonts.download_managed_font(settings, client=client)

    # Same-length corruption must be caught by the SHA-256 check.
    path = fonts.installed_font_path(settings)
    path.write_bytes(b"X" * len(FONT_PAYLOAD))
    ok, message = fonts.validate_managed_font(settings)
    assert ok is False
    assert "SHA-256" in message

    # Truncation must be caught by the size check.
    path.write_bytes(b"short")
    ok, message = fonts.validate_managed_font(settings)
    assert ok is False
    assert "size" in message

    # A matching file without a complete manifest is not a registered install.
    path.write_bytes(FONT_PAYLOAD)
    manifest = fonts.font_manifest_path(settings)
    manifest.unlink()
    ok, message = fonts.validate_managed_font(settings)
    assert ok is False
    assert "manifest" in message

    # A malformed manifest is rejected as well.
    manifest.write_text("{not-json", encoding="utf-8")
    ok, message = fonts.validate_managed_font(settings)
    assert ok is False
    assert "manifest" in message


def test_download_managed_font_only_allows_font_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    wrong_host = catalog.FontSpec(
        name="NotoSansCJKsc-Regular.otf",
        family="Noto Sans CJK SC",
        url="https://github.com/notofonts/noto-cjk/font.otf",
        sha256=hashlib.sha256(FONT_PAYLOAD).hexdigest(),
        size_bytes=len(FONT_PAYLOAD),
        license="OFL-1.1",
    )
    monkeypatch.setattr(catalog, "MANAGED_FONT", wrong_host)
    http = FakeFontHttp()
    with http.client() as client, pytest.raises(DownloadError):
        fonts.download_managed_font(settings, client=client)
    assert http.requests == []

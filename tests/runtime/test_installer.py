"""Managed runtime installer tests: downloads, hashes, validation and state."""

from __future__ import annotations

import gzip
import hashlib
import os
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from filelock import FileLock

from vidtrans.config import Settings
from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog, installer
from vidtrans.runtime.state import load_state

PLATFORM = catalog.platform_key()
YT_BINARY = b"#!/bin/sh\necho yt-dlp\n"
FFMPEG_BINARY = b"#!/bin/sh\necho ffmpeg\n"
FFPROBE_BINARY = b"#!/bin/sh\necho ffprobe\n"
ASS_FILTERS = """Filters:
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
"""
ENCODERS = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
"""


class ValidationRunner:
    """Fake subprocess runner answering staged-binary validation probes."""

    def __init__(
        self,
        *,
        ytdlp_ok: bool = True,
        ass: bool = True,
        x264: bool = True,
        ffprobe_ok: bool = True,
    ) -> None:
        self.ytdlp_ok = ytdlp_ok
        self.ass = ass
        self.x264 = x264
        self.ffprobe_ok = ffprobe_ok
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if args[1:] == ["--version"]:
            return subprocess.CompletedProcess(
                args, 0 if self.ytdlp_ok else 1, "2026.12.12\n", "" if self.ytdlp_ok else "bad"
            )
        if args[1:] == ["-version"]:
            return subprocess.CompletedProcess(
                args, 0 if self.ffprobe_ok else 1, "ffprobe version 6.1.1\n", "" if self.ffprobe_ok else "bad"
            )
        if args[1:] == ["-hide_banner", "-filters"]:
            filters = ASS_FILTERS if self.ass else "Filters:\n ... subtitles V->V x\n"
            return subprocess.CompletedProcess(args, 0, filters, "")
        if args[1:] == ["-hide_banner", "-encoders"]:
            encoders = ENCODERS if self.x264 else "Encoders:\n V..... aac aac\n"
            return subprocess.CompletedProcess(args, 0, encoders, "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected arguments")


class FakeHttp:
    """Serve configured payloads through a mock httpx transport."""

    def __init__(
        self,
        payloads: dict[str, bytes],
        redirects: dict[str, str] | None = None,
        *,
        delay_s: float = 0.0,
    ) -> None:
        self.payloads = payloads
        self.redirects = redirects or {}
        self.delay_s = delay_s
        self.requests: list[str] = []
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        with self._lock:
            self.requests.append(url)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.delay_s:
                time.sleep(self.delay_s)
            if url in self.redirects:
                return httpx.Response(302, headers={"Location": self.redirects[url]})
            if url in self.payloads:
                return httpx.Response(200, content=self.payloads[url])
            return httpx.Response(404)
        finally:
            with self._lock:
                self.active -= 1

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler), follow_redirects=False
        )


def _asset(
    component: str, url: str, payload: bytes, *, sha: str | None = None, size: int | None = None
) -> catalog.DownloadAsset:
    return catalog.DownloadAsset(
        component=component,
        filename=url.rsplit("/", 1)[-1],
        url=url,
        sha256=sha if sha is not None else hashlib.sha256(payload).hexdigest(),
        size_bytes=size if size is not None else len(payload),
    )


def _ytdlp_spec(versions: list[str]) -> tuple[catalog.ToolSpec, dict[str, bytes]]:
    """Build a fake yt-dlp catalog and URL -> payload map for given versions."""

    releases: list[catalog.ToolRelease] = []
    payloads: dict[str, bytes] = {}
    for version in versions:
        url = f"https://github.com/test/yt-dlp/{version}"
        payloads[url] = YT_BINARY + version.encode()
        releases.append(
            catalog.ToolRelease(
                version=version,
                label="latest" if not releases else "",
                notes="",
                assets={PLATFORM: (_asset("yt-dlp", url, payloads[url]),)},
            )
        )
    spec = catalog.ToolSpec(
        id="yt-dlp", label="yt-dlp", description="test", notes="", releases=tuple(releases)
    )
    return spec, payloads


def _ffmpeg_spec(version: str = "b6.1.1") -> tuple[catalog.ToolSpec, dict[str, bytes]]:
    ffmpeg_payload = gzip.compress(FFMPEG_BINARY)
    ffprobe_payload = gzip.compress(FFPROBE_BINARY)
    ffmpeg_url = f"https://github.com/test/ffmpeg/{version}/ffmpeg-{PLATFORM}.gz"
    ffprobe_url = f"https://github.com/test/ffmpeg/{version}/ffprobe-{PLATFORM}.gz"
    payloads = {ffmpeg_url: ffmpeg_payload, ffprobe_url: ffprobe_payload}
    release = catalog.ToolRelease(
        version=version,
        label="latest",
        notes="",
        assets={
            PLATFORM: (
                _asset("ffmpeg", ffmpeg_url, ffmpeg_payload),
                _asset("ffprobe", ffprobe_url, ffprobe_payload),
            )
        },
    )
    spec = catalog.ToolSpec(
        id="ffmpeg", label="ffmpeg", description="test", notes="", releases=(release,)
    )
    return spec, payloads


def _patch_catalog(
    monkeypatch: pytest.MonkeyPatch, tool: str, spec: catalog.ToolSpec
) -> None:
    monkeypatch.setitem(catalog.TOOL_CATALOG, tool, spec)


def _assert_no_staging(settings: Settings, tool: str) -> None:
    root = settings.data_path / "runtimes" / tool
    if root.exists():
        assert [p.name for p in root.iterdir() if p.name.startswith(".staging")] == []


def test_install_ytdlp_downloads_verifies_redirects_and_activates_nothing(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, payloads = _ytdlp_spec(["2026.12.12"])
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    source_url = next(iter(payloads))
    redirect_url = "https://release-assets.githubusercontent.com/objects/yt-dlp"
    http = FakeHttp({redirect_url: payloads[source_url]}, {source_url: redirect_url})
    runner = ValidationRunner()
    with http.client() as client:
        result = installer.install_tool(
            settings, "yt-dlp", "2026.12.12", client=client, runner=runner
        )

    assert result == "2026.12.12"
    final_dir = settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12"
    binary = final_dir / catalog.binary_name("yt-dlp", PLATFORM)
    assert binary.is_file()
    assert binary.read_bytes() == payloads[source_url]
    if os.name != "nt":
        assert binary.stat().st_mode & stat.S_IXUSR
    assert http.requests == [source_url, redirect_url]
    assert any(call[-1] == "--version" for call in runner.calls)

    state = load_state(settings.data_path).for_tool("yt-dlp")
    assert state.active is None
    assert state.previous is None
    assert state.installed["2026.12.12"].size_bytes == len(payloads[source_url])
    _assert_no_staging(settings, "yt-dlp")


def test_install_ytdlp_without_version_uses_latest(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, payloads = _ytdlp_spec(["2026.12.12"])
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    url, payload = next(iter(payloads.items()))
    http = FakeHttp({url: payload})
    with http.client() as client:
        version = installer.install_tool(
            settings, "yt-dlp", None, client=client, runner=ValidationRunner()
        )
    assert version == "2026.12.12"
    assert (settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12").is_dir()


def test_install_ffmpeg_extracts_both_gz_binaries_and_validates(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, payloads = _ffmpeg_spec()
    _patch_catalog(monkeypatch, "ffmpeg", spec)
    http = FakeHttp(payloads)
    runner = ValidationRunner()
    with http.client() as client:
        version = installer.install_tool(settings, "ffmpeg", "b6.1.1", client=client, runner=runner)

    assert version == "b6.1.1"
    final_dir = settings.data_path / "runtimes" / "ffmpeg" / "b6.1.1"
    ffmpeg_bin = final_dir / catalog.binary_name("ffmpeg", PLATFORM)
    ffprobe_bin = final_dir / catalog.binary_name("ffprobe", PLATFORM)
    assert ffmpeg_bin.read_bytes() == FFMPEG_BINARY
    assert ffprobe_bin.read_bytes() == FFPROBE_BINARY
    assert any(call[-2:] == ["-hide_banner", "-filters"] for call in runner.calls)
    assert any(call[-2:] == ["-hide_banner", "-encoders"] for call in runner.calls)
    assert any(call[1:] == ["-version"] for call in runner.calls)
    state = load_state(settings.data_path).for_tool("ffmpeg")
    assert "b6.1.1" in state.installed
    assert state.active is None


@pytest.mark.parametrize(
    "runner_kwargs",
    [
        {"ass": False},
        {"x264": False},
        {"ffprobe_ok": False},
    ],
)
def test_install_ffmpeg_rejects_invalid_binaries(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, runner_kwargs: dict[str, bool]
) -> None:
    spec, payloads = _ffmpeg_spec()
    _patch_catalog(monkeypatch, "ffmpeg", spec)
    http = FakeHttp(payloads)
    with http.client() as client, pytest.raises(DownloadError):
        installer.install_tool(
            settings, "ffmpeg", "b6.1.1", client=client, runner=ValidationRunner(**runner_kwargs)
        )
    assert not (settings.data_path / "runtimes" / "ffmpeg" / "b6.1.1").exists()
    assert load_state(settings.data_path).for_tool("ffmpeg").installed == {}
    _assert_no_staging(settings, "ffmpeg")


def test_install_ytdlp_rejects_failing_validation(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, payloads = _ytdlp_spec(["2026.12.12"])
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    url, payload = next(iter(payloads.items()))
    http = FakeHttp({url: payload})
    with http.client() as client, pytest.raises(DownloadError):
        installer.install_tool(
            settings,
            "yt-dlp",
            "2026.12.12",
            client=client,
            runner=ValidationRunner(ytdlp_ok=False),
        )
    assert not (settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12").exists()
    assert load_state(settings.data_path).for_tool("yt-dlp").installed == {}
    _assert_no_staging(settings, "yt-dlp")


def test_install_rejects_hash_or_size_mismatch(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = YT_BINARY
    url = "https://github.com/test/yt-dlp/bad-hash"
    bad_asset = _asset("yt-dlp", url, payload, sha="0" * 64)
    spec = catalog.ToolSpec(
        id="yt-dlp",
        label="yt-dlp",
        description="test",
        notes="",
        releases=(
            catalog.ToolRelease(
                version="2026.12.12", label="latest", notes="", assets={PLATFORM: (bad_asset,)}
            ),
        ),
    )
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    http = FakeHttp({url: payload})
    with http.client() as client, pytest.raises(DownloadError, match="SHA-256"):
        installer.install_tool(settings, "yt-dlp", "2026.12.12", client=client, runner=ValidationRunner())
    assert not (settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12").exists()
    assert load_state(settings.data_path).for_tool("yt-dlp").installed == {}
    _assert_no_staging(settings, "yt-dlp")

    wrong_size = _asset("yt-dlp", url, payload, size=len(payload) + 10)
    spec = catalog.ToolSpec(
        id="yt-dlp",
        label="yt-dlp",
        description="test",
        notes="",
        releases=(
            catalog.ToolRelease(
                version="2026.12.12", label="latest", notes="", assets={PLATFORM: (wrong_size,)}
            ),
        ),
    )
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    with http.client() as client, pytest.raises(DownloadError, match="size"):
        installer.install_tool(
            settings, "yt-dlp", "2026.12.12", client=client, runner=ValidationRunner()
        )
    assert not (settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12").exists()


def test_install_rejects_disallowed_hosts(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = YT_BINARY
    destination = tmp_path / "download.bin"
    with pytest.raises(DownloadError, match="host"):
        installer.download_file(
            "https://evil.example/yt-dlp",
            destination,
            expected_sha256=hashlib.sha256(payload).hexdigest(),
        )
    assert not destination.exists()

    url = "https://github.com/test/yt-dlp/redirect-evil"
    spec = catalog.ToolSpec(
        id="yt-dlp",
        label="yt-dlp",
        description="test",
        notes="",
        releases=(
            catalog.ToolRelease(
                version="2026.12.12",
                label="latest",
                notes="",
                assets={PLATFORM: (_asset("yt-dlp", url, payload),)},
            ),
        ),
    )
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    http = FakeHttp({}, {url: "https://evil.example/payload"})
    with http.client() as client, pytest.raises(DownloadError, match="host"):
        installer.install_tool(
            settings, "yt-dlp", "2026.12.12", client=client, runner=ValidationRunner()
        )
    assert http.requests == [url]
    assert not (settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12").exists()


def test_install_validates_tool_version_and_paths(settings: Settings) -> None:
    with pytest.raises(ValidationError):
        installer.install_tool(settings, "../evil", "1.0.0", client=None, runner=ValidationRunner())
    with pytest.raises(ValidationError):
        installer.install_tool(
            settings, "yt-dlp", "../../etc/passwd", client=None, runner=ValidationRunner()
        )
    with pytest.raises(ValidationError):
        installer.install_tool(
            settings, "yt-dlp", "1999.01.01", client=None, runner=ValidationRunner()
        )
    assert not (settings.data_path / "runtimes").exists()


def test_install_is_idempotent_and_serialized_across_threads(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, payloads = _ytdlp_spec(["2026.12.12"])
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    url, payload = next(iter(payloads.items()))
    http = FakeHttp({url: payload}, delay_s=0.05)

    def run_install() -> str:
        with http.client() as client:
            return installer.install_tool(
                settings, "yt-dlp", "2026.12.12", client=client, runner=ValidationRunner()
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _i: run_install(), range(2)))
    assert results == ["2026.12.12", "2026.12.12"]
    assert http.requests == [url]
    assert http.max_active == 1
    state = load_state(settings.data_path).for_tool("yt-dlp")
    assert list(state.installed) == ["2026.12.12"]
    _assert_no_staging(settings, "yt-dlp")


def test_activate_rollback_delete_lifecycle(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, payloads = _ytdlp_spec(["2.0.0", "1.0.0"])
    _patch_catalog(monkeypatch, "yt-dlp", spec)
    http = FakeHttp(payloads)
    with http.client() as client:
        installer.install_tool(settings, "yt-dlp", "1.0.0", client=client, runner=ValidationRunner())
        installer.install_tool(settings, "yt-dlp", "2.0.0", client=client, runner=ValidationRunner())

    with pytest.raises(NotFoundError):
        installer.activate_tool(settings, "yt-dlp", "3.0.0")
    with pytest.raises(ValidationError):
        installer.activate_tool(settings, "yt-dlp", "../evil")

    assert installer.activate_tool(settings, "yt-dlp", "1.0.0") == "1.0.0"
    state = load_state(settings.data_path).for_tool("yt-dlp")
    assert (state.active, state.previous) == ("1.0.0", None)

    installer.activate_tool(settings, "yt-dlp", "2.0.0")
    state = load_state(settings.data_path).for_tool("yt-dlp")
    assert (state.active, state.previous) == ("2.0.0", "1.0.0")

    assert installer.rollback_tool(settings, "yt-dlp") == "1.0.0"
    state = load_state(settings.data_path).for_tool("yt-dlp")
    assert (state.active, state.previous) == ("1.0.0", None)
    with pytest.raises(ValidationError):
        installer.rollback_tool(settings, "yt-dlp")

    with pytest.raises(ValidationError):
        installer.delete_tool_version(settings, "yt-dlp", "1.0.0")

    installer.activate_tool(settings, "yt-dlp", "2.0.0")
    installer.delete_tool_version(settings, "yt-dlp", "1.0.0")
    state = load_state(settings.data_path).for_tool("yt-dlp")
    assert list(state.installed) == ["2.0.0"]
    assert state.previous is None
    assert not (settings.data_path / "runtimes" / "yt-dlp" / "1.0.0").exists()
    with pytest.raises(NotFoundError):
        installer.delete_tool_version(settings, "yt-dlp", "1.0.0")
    with pytest.raises(ValidationError):
        installer.delete_tool_version(settings, "yt-dlp", "../../x")
    with pytest.raises(NotFoundError):
        installer.activate_tool(settings, "ffmpeg", "b6.1.1")


def test_state_lock_file_blocks_other_operations_and_is_created(settings: Settings) -> None:
    lock_path = installer.state_lock_path(settings)
    assert lock_path == settings.data_path / "runtimes" / ".state.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    outer = FileLock(str(lock_path))
    outer.acquire(timeout=0)
    errors: list[BaseException] = []

    def run() -> None:
        try:
            installer.activate_tool(settings, "yt-dlp", "1.0.0")
        except BaseException as exc:  # noqa: BLE001 - surfaced in assertions
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        time.sleep(0.2)
        assert thread.is_alive()
    finally:
        outer.release()
    thread.join(5)
    assert not thread.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], NotFoundError)
    assert lock_path.exists()


def test_state_lock_times_out_with_clear_validation_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = installer.state_lock_path(settings)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    outer = FileLock(str(lock_path))
    outer.acquire(timeout=0)
    monkeypatch.setattr(installer, "_STATE_LOCK_TIMEOUT_S", 0.05)
    try:
        started = time.monotonic()
        with pytest.raises(ValidationError, match="运行环境状态正在被其他操作占用，请稍后重试"):
            installer.activate_tool(settings, "yt-dlp", "1.0.0")
        assert time.monotonic() - started < 2.0
    finally:
        outer.release()

    with pytest.raises(NotFoundError):
        installer.activate_tool(settings, "yt-dlp", "1.0.0")

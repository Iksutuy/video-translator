"""Runtime tool resolution precedence and execution validation tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from vidtrans.config import Settings
from vidtrans.runtime import catalog, resolver
from vidtrans.runtime.state import InstalledVersion, RuntimeState, save_state

PLATFORM = catalog.platform_key()
FFMPEG_BIN = catalog.binary_name("ffmpeg", PLATFORM)
FFPROBE_BIN = catalog.binary_name("ffprobe", PLATFORM)
YTDLP_BIN = catalog.binary_name("yt-dlp", PLATFORM)

ASS_FILTERS = """Filters:
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
"""
ENCODERS = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
"""


class FakeRunner:
    """Answer version/filter/encoder probes deterministically."""

    def __init__(
        self,
        *,
        version: str = "6.1.1",
        ytdlp_version: str = "2026.12.12",
        filters: str = ASS_FILTERS,
        encoders: str = ENCODERS,
        code: int = 0,
        stderr: str = "",
        missing: bool = False,
    ) -> None:
        self.version = version
        self.ytdlp_version = ytdlp_version
        self.filters = filters
        self.encoders = encoders
        self.code = code
        self.stderr = stderr
        self.missing = missing
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if self.missing:
            raise FileNotFoundError(args[0])
        if self.code != 0:
            return subprocess.CompletedProcess(args, self.code, "", self.stderr or "boom")
        if args[-1] == "--version":
            return subprocess.CompletedProcess(args, 0, f"{self.ytdlp_version}\n", "")
        if args[1:] == ["-version"]:
            return subprocess.CompletedProcess(
                args, 0, f"{Path(args[0]).name} version {self.version}\n", ""
            )
        if args[1:] == ["-hide_banner", "-filters"]:
            return subprocess.CompletedProcess(args, 0, self.filters, "")
        if args[1:] == ["-hide_banner", "-encoders"]:
            return subprocess.CompletedProcess(args, 0, self.encoders, "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected arguments")


@pytest.fixture()
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Clear tool-related environment variables and disable PATH lookup."""

    for name in (
        "VIDTRANS_YTDLP",
        "VIDTRANS_FFMPEG",
        "VIDTRANS_FFMPEG_BIN",
        "VIDTRANS_FFPROBE",
        "VIDTRANS_FFPROBE_BIN",
        "VIDTRANS_BUNDLED_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    monkeypatch.setattr(resolver, "_repo_root", lambda: tmp_path / "repo")
    return tmp_path


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(data_dir=tmp_path / "data", secret_key="test", **overrides)


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"binary")
    return path


def _activate(data_dir: Path, tool: str, version: str) -> None:
    state = RuntimeState()
    tool_state = state.for_tool(tool)
    tool_state.active = version
    tool_state.installed[version] = InstalledVersion(version, "2026-12-28T00:00:00+00:00", 6)
    save_state(data_dir, state)


def test_ffmpeg_precedence_env_then_managed_then_bundled_then_path(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(isolated, ffmpeg_bin="/config/ffmpeg")
    managed = _touch(settings.data_path / "runtimes" / "ffmpeg" / "b6.1.1" / FFMPEG_BIN)
    _activate(settings.data_path, "ffmpeg", "b6.1.1")
    bundle = isolated / "bundle"
    _touch(bundle / FFMPEG_BIN)
    monkeypatch.setattr(resolver.shutil, "which", lambda name: f"/usr/bin/{name}")

    by_env = resolver.resolve_ffmpeg(
        settings, env={"VIDTRANS_FFMPEG": "/env/ffmpeg"}, state=resolver.load_state(settings.data_path)
    )
    assert (by_env.source, by_env.path, by_env.command) == (
        "env",
        "/env/ffmpeg",
        ("/env/ffmpeg",),
    )
    assert by_env.ok is True

    by_config = resolver.resolve_ffmpeg(
        settings, env={}, state=resolver.load_state(settings.data_path)
    )
    assert (by_config.source, by_config.path) == ("env", "/config/ffmpeg")

    no_config = _settings(isolated, bundled_dir=bundle)
    by_managed = resolver.resolve_ffmpeg(
        no_config, env={}, state=resolver.load_state(no_config.data_path)
    )
    assert (by_managed.source, by_managed.path) == ("managed", str(managed))

    empty_state = RuntimeState()
    by_bundled = resolver.resolve_ffmpeg(no_config, env={}, state=empty_state)
    assert (by_bundled.source, by_bundled.path) == ("bundled", str(bundle / FFMPEG_BIN))

    no_bundle = _settings(isolated)
    by_path = resolver.resolve_ffmpeg(no_bundle, env={}, state=empty_state)
    assert (by_path.source, by_path.path) == ("path", f"/usr/bin/{FFMPEG_BIN}")


def test_bundled_dir_env_and_resources_layout(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(isolated)
    resources = isolated / "resources"
    binary = _touch(resources / "ffmpeg" / FFMPEG_BIN)
    by_env = resolver.resolve_ffmpeg(
        settings, env={"VIDTRANS_BUNDLED_DIR": str(resources)}, state=RuntimeState()
    )
    assert (by_env.source, by_env.path) == ("bundled", str(binary))

    direct = isolated / "flat"
    flat = _touch(direct / FFMPEG_BIN)
    by_settings = resolver.resolve_ffmpeg(
        _settings(isolated, bundled_dir=direct), env={}, state=RuntimeState()
    )
    assert (by_settings.source, by_settings.path) == ("bundled", str(flat))
    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)


def test_ffprobe_resolves_independently(isolated: Path) -> None:
    settings = _settings(isolated)
    bundle = isolated / "bundle"
    _touch(bundle / FFPROBE_BIN)
    resolved = resolver.resolve_ffprobe(
        settings, env={"VIDTRANS_BUNDLED_DIR": str(bundle)}, state=RuntimeState()
    )
    assert (resolved.source, resolved.path, resolved.command) == (
        "bundled",
        str(bundle / FFPROBE_BIN),
        (str(bundle / FFPROBE_BIN),),
    )


def test_ffmpeg_missing_when_no_candidate(isolated: Path) -> None:
    resolved = resolver.resolve_ffmpeg(_settings(isolated), env={}, state=RuntimeState())
    assert resolved.source == "missing"
    assert resolved.path is None
    assert resolved.ok is False
    assert resolved.command == ()
    assert resolved.message


def test_ffmpeg_dev_fallback_uses_build_resources(isolated: Path) -> None:
    repo = isolated / "repo"
    binary = _touch(repo / "desktop" / "build-resources" / "ffmpeg" / FFMPEG_BIN)
    resolved = resolver.resolve_ffmpeg(_settings(isolated), env={}, state=RuntimeState())
    assert (resolved.source, resolved.path) == ("dev", str(binary))


def test_ytdlp_precedence_env_managed_bundled_path_dev(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(isolated)
    managed = _touch(settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12" / YTDLP_BIN)
    _activate(settings.data_path, "yt-dlp", "2026.12.12")

    env_ytdlp = _touch(isolated / ("env-" + YTDLP_BIN))
    by_env = resolver.resolve_ytdlp(settings, env={"VIDTRANS_YTDLP": str(env_ytdlp)})
    assert (by_env.source, by_env.path, by_env.command) == (
        "env",
        str(env_ytdlp),
        (str(env_ytdlp),),
    )

    by_managed = resolver.resolve_ytdlp(settings, env={})
    assert (by_managed.source, by_managed.path, by_managed.command) == (
        "managed",
        str(managed),
        (str(managed),),
    )

    bundle = isolated / "bundle"
    bundled = _touch(bundle / YTDLP_BIN)
    by_bundled = resolver.resolve_ytdlp(
        settings, env={"VIDTRANS_BUNDLED_DIR": str(bundle)}, state=RuntimeState()
    )
    assert (by_bundled.source, by_bundled.path) == ("bundled", str(bundled))

    monkeypatch.setattr(resolver.shutil, "which", lambda name: "/usr/bin/yt-dlp")
    by_path = resolver.resolve_ytdlp(settings, env={}, state=RuntimeState())
    assert (by_path.source, by_path.path) == ("path", "/usr/bin/yt-dlp")

    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    by_dev = resolver.resolve_ytdlp(settings, env={}, state=RuntimeState())
    assert by_dev.source == "dev"
    assert by_dev.ok is True
    assert by_dev.command == (sys.executable, "-m", "yt_dlp")


def test_ytdlp_frozen_uses_hidden_cli_fallback(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    resolved = resolver.resolve_ytdlp(_settings(isolated), env={}, state=RuntimeState())
    assert resolved.source == "dev"
    assert resolved.ok is True
    assert resolved.command == (sys.executable, "_ytdlp")


def test_ytdlp_missing_module_reports_missing(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolver.importlib.util, "find_spec", lambda _name: None)
    resolved = resolver.resolve_ytdlp(_settings(isolated), env={}, state=RuntimeState())
    assert resolved.source == "missing"
    assert resolved.ok is False
    assert resolved.command == ()
    assert resolved.message


def test_probe_version_for_each_tool() -> None:
    runner = FakeRunner()
    ok, version, message = resolver.probe_version("yt-dlp", ("/bin/yt-dlp",), runner=runner)
    assert (ok, version, message) == (True, "2026.12.12", "")
    assert runner.calls[-1] == ["/bin/yt-dlp", "--version"]

    ok, version, message = resolver.probe_version("ffmpeg", ("/bin/ffmpeg",), runner=runner)
    assert (ok, version, message) == (True, "6.1.1", "")
    assert runner.calls[-1] == ["/bin/ffmpeg", "-version"]

    ok, version, message = resolver.probe_version("ffprobe", ("/bin/ffprobe",), runner=runner)
    assert (ok, version, message) == (True, "6.1.1", "")
    assert runner.calls[-1] == ["/bin/ffprobe", "-version"]


def test_probe_version_failures() -> None:
    missing = FakeRunner(missing=True)
    ok, version, message = resolver.probe_version("ffmpeg", ("/missing/ffmpeg",), runner=missing)
    assert ok is False
    assert version is None
    assert "not found" in message

    failing = FakeRunner(code=2, stderr="bad binary")
    ok, version, message = resolver.probe_version("yt-dlp", ("/bad/yt",), runner=failing)
    assert (ok, version) == (False, None)
    assert "bad binary" in message


def test_validate_installation_rules() -> None:
    runner = FakeRunner()
    assert resolver.validate_installation("yt-dlp", ("/bin/yt-dlp",), runner=runner) == (True, "")
    assert runner.calls[-1] == ["/bin/yt-dlp", "--version"]

    ok, message = resolver.validate_installation("ffmpeg", ("/bin/ffmpeg",), runner=runner)
    assert (ok, message) == (True, "")
    assert ["/bin/ffmpeg", "-hide_banner", "-filters"] in runner.calls
    assert ["/bin/ffmpeg", "-hide_banner", "-encoders"] in runner.calls

    assert resolver.validate_installation("ffprobe", ("/bin/ffprobe",), runner=runner) == (True, "")

    no_ass = FakeRunner(filters="Filters:\n ... subtitles V->V x\n")
    ok, message = resolver.validate_installation("ffmpeg", ("/bin/ffmpeg",), runner=no_ass)
    assert ok is False
    assert "ass" in message

    no_x264 = FakeRunner(encoders="Encoders:\n V..... aac aac\n")
    ok, message = resolver.validate_installation("ffmpeg", ("/bin/ffmpeg",), runner=no_x264)
    assert ok is False
    assert "libx264" in message

    bad_probe = FakeRunner(code=1, stderr="ffprobe failed")
    ok, message = resolver.validate_installation("ffprobe", ("/bin/ffprobe",), runner=bad_probe)
    assert ok is False
    assert "ffprobe failed" in message


def test_parse_helpers() -> None:
    assert resolver.has_filter(ASS_FILTERS, "ass") is True
    assert resolver.has_filter(ASS_FILTERS, "sub") is False
    assert resolver.parse_encoder_names(ENCODERS) == {"libx264"}

def test_invalid_env_override_falls_back_to_managed(
    isolated: Path,
) -> None:
    settings = _settings(isolated)
    managed = _touch(settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12" / YTDLP_BIN)
    _activate(settings.data_path, "yt-dlp", "2026.12.12")

    resolved = resolver.resolve_ytdlp(
        settings, env={"VIDTRANS_YTDLP": str(isolated / ("missing-" + YTDLP_BIN))}
    )

    assert (resolved.source, resolved.path) == ("managed", str(managed))


def _dev_ytdlp(*, frozen: bool = False) -> resolver.ResolvedTool:
    command = (sys.executable, "_ytdlp") if frozen else (sys.executable, "-m", "yt_dlp")
    return resolver.ResolvedTool(
        tool="yt-dlp", source="dev", path=sys.executable, command=command, ok=True
    )


@pytest.fixture(autouse=True)
def _reset_frozen_ytdlp_cache() -> Any:
    resolver.reset_frozen_ytdlp_cache()
    yield
    resolver.reset_frozen_ytdlp_cache()


def test_probe_ytdlp_version_reads_metadata_for_dev_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner()
    monkeypatch.setattr(resolver, "bundled_ytdlp_version", lambda: "2099.01.01")

    dev = resolver.probe_ytdlp_version(_dev_ytdlp(), runner=runner)

    assert dev == (True, "2099.01.01", "")
    assert runner.calls == []


def test_probe_ytdlp_version_frozen_probes_hidden_cli_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(resolver, "bundled_ytdlp_version", lambda: "2099.01.01")
    runner = FakeRunner()
    resolved = _dev_ytdlp(frozen=True)

    first = resolver.probe_ytdlp_version(resolved, runner=runner)
    second = resolver.probe_ytdlp_version(resolved, runner=runner)

    assert first == second == (True, "2026.12.12", "")
    assert runner.calls == [[sys.executable, "_ytdlp", "--version"]]


def test_probe_ytdlp_version_frozen_broken_hidden_cli_fails_despite_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(resolver, "bundled_ytdlp_version", lambda: "2099.01.01")
    calls: list[list[str]] = []

    def broken_runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 1, "", "hidden cli exploded")

    resolved = _dev_ytdlp(frozen=True)
    ok, version, message = resolver.probe_ytdlp_version(resolved, runner=broken_runner)

    assert ok is False
    assert version is None
    assert "hidden cli exploded" in message
    assert calls == [[sys.executable, "_ytdlp", "--version"]]

    cached = resolver.probe_ytdlp_version(resolved, runner=broken_runner)
    assert cached[0] is False
    assert len(calls) == 1


def test_probe_ytdlp_version_falls_back_to_hidden_cli_when_metadata_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    calls: list[list[str]] = []

    def runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        if args and args[-1] == "--version":
            return subprocess.CompletedProcess(args, 0, "2026.12.12\n", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")

    monkeypatch.setattr(resolver, "bundled_ytdlp_version", lambda: None)

    ok, version, message = resolver.probe_ytdlp_version(
        _dev_ytdlp(frozen=True), runner=runner
    )

    assert (ok, version, message) == (True, "2026.12.12", "")
    assert calls == [[sys.executable, "_ytdlp", "--version"]]

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    calls.clear()
    ok, version, _ = resolver.probe_ytdlp_version(_dev_ytdlp(), runner=runner)
    assert (ok, version) == (True, "2026.12.12")
    assert calls == [[sys.executable, "-m", "yt_dlp", "--version"]]


def test_probe_ytdlp_version_keeps_executing_managed_binaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner()
    monkeypatch.setattr(resolver, "bundled_ytdlp_version", lambda: "from-metadata")
    managed = resolver.ResolvedTool(
        tool="yt-dlp",
        source="managed",
        path="/data/runtimes/yt-dlp/2026.12.12/yt-dlp",
        command=("/data/runtimes/yt-dlp/2026.12.12/yt-dlp",),
        ok=True,
    )

    ok, version, message = resolver.probe_ytdlp_version(managed, runner=runner)

    assert (ok, version, message) == (True, "2026.12.12", "")
    assert runner.calls == [["/data/runtimes/yt-dlp/2026.12.12/yt-dlp", "--version"]]


def test_bundled_ytdlp_version_reads_distribution_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.metadata

    assert resolver.bundled_ytdlp_version() == importlib.metadata.version("yt-dlp")

    def missing(_name: str) -> str:
        raise importlib.metadata.PackageNotFoundError("yt-dlp")

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert resolver.bundled_ytdlp_version() is None

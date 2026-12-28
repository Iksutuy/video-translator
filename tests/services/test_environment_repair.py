"""Environment repair service tests with mocked network and runners."""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from vidtrans import cli
from vidtrans.config import Settings
from vidtrans.domain.errors import ValidationError
from vidtrans.runtime import catalog, fonts, resolver, status
from vidtrans.runtime.resolver import ResolvedTool
from vidtrans.runtime.state import InstalledVersion, RuntimeState, load_state, save_state
from vidtrans.services.environment_repair import repair_environment

PLATFORM = catalog.platform_key()
GIB = 1024**3
ASS_FILTERS = """Filters:
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
"""
ENCODERS = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
"""
ENCODERS_WITH_VT = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
 V....D h264_videotoolbox    VideoToolbox H.264 Encoder
"""
YTDLP_PAYLOAD = b"good-yt-dlp-binary"
FFMPEG_PAYLOAD = b"good-ffmpeg-binary"
FFPROBE_PAYLOAD = b"good-ffprobe-binary"
FONT_PAYLOAD = b"managed-font-payload"


class FakeHttp:
    """Serve pinned tool/font payloads through an httpx mock transport."""

    def __init__(self, payloads: dict[str, bytes]) -> None:
        self.payloads = payloads
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        if url in self.payloads:
            return httpx.Response(200, content=self.payloads[url])
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler), follow_redirects=False
        )


class RepairRunner:
    """Fake subprocess runner validating binaries and answering probes.

    A resolved binary whose file content contains ``broken`` fails probes; this
    lets tests model a corrupted managed install that must be reinstalled.
    """

    def __init__(self, *, encoders: str = ENCODERS) -> None:
        self.encoders = encoders
        self.calls: list[list[str]] = []

    @staticmethod
    def _broken(path: str) -> bool:
        try:
            return b"broken" in Path(path).read_bytes()
        except OSError:
            return False

    def __call__(
        self, args: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        broken = self._broken(args[0])
        if args[1:] == ["--version"]:
            if broken:
                return subprocess.CompletedProcess(args, 1, "", "broken yt-dlp")
            return subprocess.CompletedProcess(args, 0, "2026.12.12\n", "")
        if args[1:] == ["-version"]:
            if broken:
                return subprocess.CompletedProcess(args, 1, "", "broken binary")
            return subprocess.CompletedProcess(
                args, 0, f"{Path(args[0]).name} version 6.1.1\n", ""
            )
        if args[1:] == ["-hide_banner", "-filters"]:
            if broken:
                return subprocess.CompletedProcess(args, 1, "", "broken binary")
            return subprocess.CompletedProcess(args, 0, ASS_FILTERS, "")
        if args[1:] == ["-hide_banner", "-encoders"]:
            if broken:
                return subprocess.CompletedProcess(args, 1, "", "broken binary")
            return subprocess.CompletedProcess(args, 0, self.encoders, "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected arguments")


def _asset(component: str, url: str, payload: bytes) -> catalog.DownloadAsset:
    return catalog.DownloadAsset(
        component=component,
        filename=url.rsplit("/", 1)[-1],
        url=url,
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
    )


def _ytdlp_spec(
    version: str = "2026.12.12", payload: bytes = YTDLP_PAYLOAD
) -> tuple[catalog.ToolSpec, dict[str, bytes]]:
    url = f"https://github.com/test/yt-dlp/releases/download/{version}/yt-dlp-{PLATFORM}"
    payloads = {url: payload}
    release = catalog.ToolRelease(
        version=version,
        label="latest",
        notes="",
        assets={PLATFORM: (_asset("yt-dlp", url, payload),)},
    )
    spec = catalog.ToolSpec(
        id="yt-dlp", label="yt-dlp", description="test", notes="", releases=(release,)
    )
    return spec, payloads


def _ffmpeg_spec(
    version: str = "b6.1.1",
    *,
    ffmpeg_payload: bytes = FFMPEG_PAYLOAD,
    ffprobe_payload: bytes = FFPROBE_PAYLOAD,
) -> tuple[catalog.ToolSpec, dict[str, bytes]]:
    ffmpeg_url = f"https://github.com/test/ffmpeg/releases/download/{version}/ffmpeg-{PLATFORM}"
    ffprobe_url = f"https://github.com/test/ffmpeg/releases/download/{version}/ffprobe-{PLATFORM}"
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


def _font_spec() -> tuple[catalog.FontSpec, dict[str, bytes]]:
    url = "https://raw.githubusercontent.com/notofonts/noto-cjk/test/NotoSansCJKsc-Regular.otf"
    spec = catalog.FontSpec(
        name="NotoSansCJKsc-Regular.otf",
        family="Noto Sans CJK SC",
        url=url,
        sha256=hashlib.sha256(FONT_PAYLOAD).hexdigest(),
        size_bytes=len(FONT_PAYLOAD),
        license="OFL-1.1",
    )
    return spec, {url: FONT_PAYLOAD}


class RepairHarness:
    """Bundled catalog/HTTP/runner fixtures for repair tests."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        self.settings = Settings(
            data_dir=tmp_path / "data",
            secret_key="test",
            ass_font="Noto Sans CJK SC",
        )
        ytdlp_spec, ytdlp_payloads = _ytdlp_spec()
        ffmpeg_spec, ffmpeg_payloads = _ffmpeg_spec()
        font_spec, font_payloads = _font_spec()
        monkeypatch.setitem(catalog.TOOL_CATALOG, "yt-dlp", ytdlp_spec)
        monkeypatch.setitem(catalog.TOOL_CATALOG, "ffmpeg", ffmpeg_spec)
        monkeypatch.setattr(catalog, "MANAGED_FONT", font_spec)
        self.payloads = {**ytdlp_payloads, **ffmpeg_payloads, **font_payloads}
        self.ytdlp_url = next(iter(ytdlp_payloads))
        self.ffmpeg_urls = set(ffmpeg_payloads)
        self.font_url = font_spec.url
        self.http = FakeHttp(self.payloads)
        self.runner = RepairRunner()
        monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
        monkeypatch.setattr(resolver, "_repo_root", lambda: tmp_path / "empty-repo")

        def missing_dev(tool: str) -> ResolvedTool:
            return ResolvedTool(
                tool=tool,
                source="missing",
                path=None,
                command=(),
                ok=False,
                message=f"{tool} not found",
            )

        monkeypatch.setattr(resolver, "_from_dev", missing_dev)
        status.clear_status_cache()

    def check_kwargs(self, *, platform: str = "linux") -> dict[str, Any]:
        return {
            "env": {},
            "platform": platform,
            "font_dirs": [],
            "registry_entries": [],
            "cuda_probe": lambda: False,
            "disk_usage_probe": lambda _path: (100 * GIB, 90 * GIB, 10 * GIB),
            "memory_probe": lambda: (16 * GIB, 8 * GIB),
        }

    def repair(self, check: str | None = None, **overrides: Any) -> dict[str, Any]:
        with self.http.client() as client:
            return repair_environment(
                self.settings,
                check,
                runner=overrides.pop("runner", self.runner),
                client=client,
                **{**self.check_kwargs(), **overrides},
            )


@pytest.fixture()
def harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> RepairHarness:
    return RepairHarness(tmp_path, monkeypatch)


def _checks(status_payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in status_payload["checks"]}


def _result_map(response: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["check"]: item for item in response["results"]}


def test_one_click_repairs_required_failures_and_refreshes_cache(
    harness: RepairHarness,
) -> None:
    response = harness.repair()

    assert [item["check"] for item in response["results"]] == [
        "ffmpeg",
        "ffprobe",
        "libass",
        "libx264",
        "yt_dlp",
        "font",
    ]
    for item in response["results"]:
        assert item["status"] == "repaired", item
        assert item["message"], item
    final_status = response["status"]
    assert final_status["ok"] is True
    assert final_status["required_ok"] is True
    checks = _checks(final_status)
    for name in ("ffmpeg", "ffprobe", "libass", "libx264", "yt_dlp", "font"):
        assert checks[name]["ok"] is True, name

    assert harness.http.requests.count(harness.ytdlp_url) == 1
    for url in harness.ffmpeg_urls:
        assert harness.http.requests.count(url) == 1
    assert harness.http.requests.count(harness.font_url) == 1

    state = load_state(harness.settings.data_path)
    assert state.for_tool("yt-dlp").active == "2026.12.12"
    assert state.for_tool("ffmpeg").active == "b6.1.1"
    assert fonts.installed_font_path(harness.settings).read_bytes() == FONT_PAYLOAD
    assert (harness.settings.data_path / "fonts" / ".complete.json").is_file()

    cache = status.status_cache_info()
    assert cache["entries"] == 1
    assert cache["in_flight"] == 0


def test_second_one_click_is_idempotent(harness: RepairHarness) -> None:
    harness.repair()
    requests_after_first = list(harness.http.requests)

    second = harness.repair()

    assert second["results"] == []
    assert second["status"]["ok"] is True
    assert harness.http.requests == requests_after_first


def test_explicit_check_repairs_only_that_check(harness: RepairHarness) -> None:
    response = harness.repair("font")

    assert len(response["results"]) == 1
    assert response["results"][0]["check"] == "font"
    assert response["results"][0]["status"] == "repaired"
    assert harness.http.requests == [harness.font_url]
    final_checks = _checks(response["status"])
    assert final_checks["font"]["ok"] is True
    assert final_checks["ffmpeg"]["ok"] is False
    assert final_checks["yt_dlp"]["ok"] is False
    assert response["status"]["ok"] is False


def test_explicit_passing_check_is_skipped(harness: RepairHarness) -> None:
    harness.repair()
    requests_after = list(harness.http.requests)

    response = harness.repair("font")

    assert response["results"] == [
        {"check": "font", "status": "skipped", "message": "检查已通过，无需修复"}
    ]
    assert harness.http.requests == requests_after


def test_unknown_check_raises_validation_error(harness: RepairHarness) -> None:
    with pytest.raises(ValidationError):
        harness.repair("no-such-check")


def test_env_override_blocks_ffmpeg_repair_with_manual_results(
    harness: RepairHarness,
) -> None:
    ffmpeg_override = harness.tmp_path / "env-ffmpeg"
    ffprobe_override = harness.tmp_path / "env-ffprobe"
    ffmpeg_override.write_bytes(b"broken ffmpeg")
    ffprobe_override.write_bytes(b"broken ffprobe")
    env = {
        "VIDTRANS_FFMPEG": str(ffmpeg_override),
        "VIDTRANS_FFPROBE": str(ffprobe_override),
    }

    response = harness.repair(env=env)

    results = _result_map(response)
    for name in ("ffmpeg", "ffprobe", "libass", "libx264"):
        assert results[name]["status"] == "manual", name
        assert "覆盖" in results[name]["message"], name
    assert results["yt_dlp"]["status"] == "repaired"
    assert results["font"]["status"] == "repaired"
    assert not any(url in harness.ffmpeg_urls for url in harness.http.requests)
    assert harness.http.requests.count(harness.ytdlp_url) == 1
    assert harness.http.requests.count(harness.font_url) == 1
    final_checks = _checks(response["status"])
    assert final_checks["ffmpeg"]["ok"] is False
    assert response["status"]["ok"] is False


def test_env_override_blocks_ytdlp_repair(harness: RepairHarness) -> None:
    ytdlp_override = harness.tmp_path / "env-ytdlp"
    ytdlp_override.write_bytes(b"broken yt-dlp")
    env = {"VIDTRANS_YTDLP": str(ytdlp_override)}

    response = harness.repair(env=env)

    result = _result_map(response)["yt_dlp"]
    assert result["status"] == "manual"
    assert "覆盖" in result["message"]
    assert harness.ytdlp_url not in harness.http.requests
    assert response["status"]["ok"] is False


def test_broken_managed_binary_is_reinstalled(harness: RepairHarness) -> None:
    binary = (
        harness.settings.data_path
        / "runtimes"
        / "yt-dlp"
        / "2026.12.12"
        / catalog.binary_name("yt-dlp", PLATFORM)
    )
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"broken managed binary")
    state = RuntimeState()
    tool_state = state.for_tool("yt-dlp")
    tool_state.active = "2026.12.12"
    tool_state.installed["2026.12.12"] = InstalledVersion(
        "2026.12.12", "2026-12-28T00:00:00+00:00", 21
    )
    save_state(harness.settings.data_path, state)

    response = harness.repair("yt_dlp")

    assert response["results"] == [
        {
            "check": "yt_dlp",
            "status": "repaired",
            "message": "已安装并启用受管 yt-dlp 2026.12.12",
        }
    ]
    assert harness.http.requests.count(harness.ytdlp_url) == 1
    assert binary.read_bytes() == YTDLP_PAYLOAD
    assert _checks(response["status"])["yt_dlp"]["ok"] is True
    assert response["status"]["required_ok"] is False


def test_font_download_failure_reports_failed_with_manual_hint(
    harness: RepairHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.http.payloads.pop(harness.font_url, None)

    response = harness.repair("font")

    result = response["results"][0]
    assert result["check"] == "font"
    assert result["status"] == "failed"
    assert "手动" in result["message"]
    assert _checks(response["status"])["font"]["ok"] is False
    assert not fonts.installed_font_path(harness.settings).exists()


def test_data_dir_repair_ensures_directory_and_rechecks(
    harness: RepairHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_mkstemp = tempfile.mkstemp
    calls = {"count": 0}

    def flaky_mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError("data directory not writable")
        return original_mkstemp(*args, **kwargs)

    monkeypatch.setattr(cli.tempfile, "mkstemp", flaky_mkstemp)

    response = harness.repair()

    results = _result_map(response)
    assert results["data_dir_writable"]["status"] == "repaired"
    assert _checks(response["status"])["data_dir_writable"]["ok"] is True


def test_hardware_failures_are_manual_or_skipped(harness: RepairHarness) -> None:
    low_disk = harness.check_kwargs()
    low_disk["disk_usage_probe"] = lambda _path: (100 * GIB, 100 * GIB, 1024)
    low_disk["memory_probe"] = lambda: (4 * GIB, 1024)

    disk_response = harness.repair("disk", **low_disk)
    assert disk_response["results"][0]["status"] == "manual"
    assert "磁盘" in disk_response["results"][0]["message"]

    memory_response = harness.repair("memory", **low_disk)
    assert memory_response["results"][0]["status"] == "manual"
    assert "内存" in memory_response["results"][0]["message"]

    for name in ("cuda", "nvenc", "videotoolbox"):
        response = harness.repair(name)
        assert response["results"] == [
            {"check": name, "status": "skipped", "message": "当前平台或硬件不适用，无需修复"}
        ], name
        assert response["status"]["ok"] is False


def test_darwin_videotoolbox_repair_installs_managed_ffmpeg(
    harness: RepairHarness,
) -> None:
    harness.runner.encoders = ENCODERS_WITH_VT

    response = harness.repair("videotoolbox", platform="darwin")

    assert response["results"] == [
        {
            "check": "videotoolbox",
            "status": "repaired",
            "message": "已安装并启用受管 ffmpeg b6.1.1",
        }
    ]
    assert harness.http.requests.count(next(iter(harness.ffmpeg_urls))) == 1
    final_checks = _checks(response["status"])
    assert final_checks["videotoolbox"]["ok"] is True
    assert final_checks["videotoolbox"]["applicable"] is True


def test_darwin_one_click_leaves_optional_videotoolbox_unrepaired(
    harness: RepairHarness,
) -> None:
    response = harness.repair(platform="darwin")

    assert {item["check"] for item in response["results"]} == {
        "ffmpeg",
        "ffprobe",
        "libass",
        "libx264",
        "yt_dlp",
        "font",
    }
    final_checks = _checks(response["status"])
    assert final_checks["videotoolbox"]["ok"] is False
    assert final_checks["videotoolbox"]["applicable"] is True
    assert response["status"]["required_ok"] is True
    assert response["status"]["ok"] is False


def test_repair_invalidates_cache_and_stores_fresh_status(
    harness: RepairHarness,
) -> None:
    first = harness.repair("font")
    assert status.status_cache_info()["entries"] == 1
    generation = status.status_cache_info()["generation"]

    second = harness.repair()
    assert status.status_cache_info()["generation"] > generation
    assert status.status_cache_info()["entries"] == 1
    assert second["status"]["ok"] is True
    assert first["status"]["ok"] is False


def test_one_click_reports_partial_failure(harness: RepairHarness) -> None:
    harness.http.payloads.pop(harness.font_url, None)

    response = harness.repair()

    results = _result_map(response)
    assert results["font"]["status"] == "failed"
    assert "手动" in results["font"]["message"]
    assert results["yt_dlp"]["status"] == "repaired"
    assert results["ffmpeg"]["status"] == "repaired"
    assert results["libass"]["status"] == "repaired"
    assert response["status"]["ok"] is False
    assert _checks(response["status"])["font"]["ok"] is False
    assert _checks(response["status"])["yt_dlp"]["ok"] is True


def test_one_click_groups_ffmpeg_install_and_activates_once(
    harness: RepairHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vidtrans.services.environment_repair as repair_module

    install_calls: list[str] = []
    activate_calls: list[tuple[str, str]] = []
    original_install = repair_module.install_tool
    original_activate = repair_module.activate_tool

    def counted_install(
        settings_arg: Settings, tool: str, version: str | None = None, **kwargs: Any
    ) -> str:
        install_calls.append(tool)
        return original_install(settings_arg, tool, version, **kwargs)

    def counted_activate(settings_arg: Settings, tool: str, version: str) -> str:
        activate_calls.append((tool, version))
        return original_activate(settings_arg, tool, version)

    monkeypatch.setattr(repair_module, "install_tool", counted_install)
    monkeypatch.setattr(repair_module, "activate_tool", counted_activate)

    response = harness.repair()

    assert install_calls.count("ffmpeg") == 1
    assert install_calls.count("yt-dlp") == 1
    assert activate_calls.count(("ffmpeg", "b6.1.1")) == 1
    assert activate_calls.count(("yt-dlp", "2026.12.12")) == 1
    results = _result_map(response)
    for name in ("ffmpeg", "ffprobe", "libass", "libx264"):
        assert results[name]["status"] == "repaired", name
        assert "受管 ffmpeg" in results[name]["message"], name


def test_ffprobe_override_blocks_only_ffprobe_repair(
    harness: RepairHarness,
) -> None:
    override = harness.tmp_path / "env-ffprobe"
    override.write_bytes(b"broken ffprobe")
    env = {"VIDTRANS_FFPROBE": str(override)}

    response = harness.repair(env=env)

    results = _result_map(response)
    assert results["ffprobe"]["status"] == "manual"
    assert "ffprobe" in results["ffprobe"]["message"]
    for name in ("ffmpeg", "libass", "libx264"):
        assert results[name]["status"] == "repaired", name
    final_checks = _checks(response["status"])
    assert final_checks["ffprobe"]["ok"] is False
    assert final_checks["ffmpeg"]["ok"] is True


def test_ffmpeg_override_still_repairs_ffprobe(harness: RepairHarness) -> None:
    override = harness.tmp_path / "env-ffmpeg"
    override.write_bytes(b"broken ffmpeg")
    env = {"VIDTRANS_FFMPEG": str(override)}

    response = harness.repair(env=env)

    results = _result_map(response)
    for name in ("ffmpeg", "libass", "libx264"):
        assert results[name]["status"] == "manual", name
    assert results["ffprobe"]["status"] == "repaired"
    final_checks = _checks(response["status"])
    assert final_checks["ffprobe"]["ok"] is True
    assert final_checks["ffmpeg"]["ok"] is False
    assert harness.http.requests.count(next(iter(harness.ffmpeg_urls))) == 1


def _setup_managed_ytdlp(
    harness: RepairHarness,
    *,
    active_bytes: bytes,
    previous_bytes: bytes | None,
) -> Path:
    root = harness.settings.data_path / "runtimes" / "yt-dlp"
    binary_name = catalog.binary_name("yt-dlp", PLATFORM)
    active_dir = root / "2026.12.12"
    active_dir.mkdir(parents=True)
    active_binary = active_dir / binary_name
    active_binary.write_bytes(active_bytes)
    state = RuntimeState()
    tool_state = state.for_tool("yt-dlp")
    tool_state.active = "2026.12.12"
    tool_state.installed["2026.12.12"] = InstalledVersion(
        "2026.12.12", "2026-12-28T00:00:00+00:00", len(active_bytes)
    )
    if previous_bytes is not None:
        previous_dir = root / "2026.11.11"
        previous_dir.mkdir(parents=True)
        (previous_dir / binary_name).write_bytes(previous_bytes)
        tool_state.previous = "2026.11.11"
        tool_state.installed["2026.11.11"] = InstalledVersion(
            "2026.11.11", "2026-11-11T00:00:00+00:00", len(previous_bytes)
        )
    save_state(harness.settings.data_path, state)
    return active_binary


def test_failed_reinstall_restores_broken_install_and_state(
    harness: RepairHarness,
) -> None:
    active_binary = _setup_managed_ytdlp(
        harness, active_bytes=b"broken managed binary", previous_bytes=b"good-old"
    )
    binary_name = active_binary.name
    root = active_binary.parent.parent
    before_state = load_state(harness.settings.data_path).for_tool("yt-dlp")
    harness.http.payloads.pop(harness.ytdlp_url, None)

    response = harness.repair("yt_dlp")

    result = response["results"][0]
    assert result["check"] == "yt_dlp"
    assert result["status"] == "failed"
    assert "安装受管 yt-dlp 失败" in result["message"]
    assert active_binary.read_bytes() == b"broken managed binary"
    assert not any("broken-backup" in item.name for item in root.iterdir())
    assert not any(item.name.startswith(f".{active_binary.parent.name}-") for item in root.iterdir())
    after_state = load_state(harness.settings.data_path).for_tool("yt-dlp")
    assert after_state.active == before_state.active == "2026.12.12"
    assert after_state.previous == before_state.previous == "2026.11.11"
    assert set(after_state.installed) == set(before_state.installed) == {
        "2026.12.12",
        "2026.11.11",
    }
    assert (root / "2026.11.11" / binary_name).read_bytes() == b"good-old"
    assert _checks(response["status"])["yt_dlp"]["ok"] is False


def test_successful_reinstall_clears_invalid_previous(
    harness: RepairHarness,
) -> None:
    active_binary = _setup_managed_ytdlp(
        harness, active_bytes=b"broken managed binary", previous_bytes=b"broken previous"
    )
    root = active_binary.parent.parent

    response = harness.repair("yt_dlp")

    assert response["results"] == [
        {
            "check": "yt_dlp",
            "status": "repaired",
            "message": "已安装并启用受管 yt-dlp 2026.12.12",
        }
    ]
    assert active_binary.read_bytes() == YTDLP_PAYLOAD
    assert not any("broken-backup" in item.name for item in root.iterdir())
    state = load_state(harness.settings.data_path).for_tool("yt-dlp")
    assert state.active == "2026.12.12"
    assert state.previous is None
    assert "2026.12.12" in state.installed
    assert "2026.11.11" in state.installed
    assert _checks(response["status"])["yt_dlp"]["ok"] is True


def test_corrupted_managed_font_is_redownloaded(harness: RepairHarness) -> None:
    with harness.http.client() as client:
        fonts.download_managed_font(harness.settings, client=client)
    font_path = fonts.installed_font_path(harness.settings)
    font_path.write_bytes(b"X" * font_path.stat().st_size)
    assert harness.http.requests == [harness.font_url]

    response = harness.repair("font")

    assert response["results"] == [
        {
            "check": "font",
            "status": "repaired",
            "message": "已下载并注册受管字体 Noto Sans CJK SC",
        }
    ]
    assert font_path.read_bytes() == FONT_PAYLOAD
    assert harness.http.requests.count(harness.font_url) == 2
    assert _checks(response["status"])["font"]["ok"] is True


def test_nvenc_with_cuda_gpu_but_missing_encoder_is_manual(
    harness: RepairHarness,
) -> None:
    response = harness.repair("nvenc", cuda_probe=lambda: True)

    result = response["results"][0]
    assert result["check"] == "nvenc"
    assert result["status"] == "manual"
    assert "NVENC" in result["message"] or "h264_nvenc" in result["message"]
    final_checks = _checks(response["status"])
    assert final_checks["nvenc"]["ok"] is False
    assert final_checks["nvenc"]["applicable"] is True
    assert harness.http.requests == []

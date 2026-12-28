"""Environment check (`vidtrans check`), `scripts/check_env.py` and compose tests."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from vidtrans import cli
from vidtrans.cli import collect_checks, find_installed_font
from vidtrans.config import Settings
from vidtrans.runtime import catalog, resolver
from vidtrans.runtime.resolver import ResolvedTool

GIB = 1024**3
FFMPEG = "/fake/bin/ffmpeg"
FFPROBE = "/fake/bin/ffprobe"
ASS_FILTERS = """Filters:
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
 ... subtitles         V->V       Render text subtitles onto input video using the libass library.
"""
NO_ASS_FILTERS = """Filters:
 ... subtitles         V->V       Render text subtitles onto input video using the libass library.
"""
ENCODERS = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder
 V....D h264_videotoolbox    VideoToolbox H.264 Encoder
"""
CPU_ONLY_ENCODERS = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
"""


class FakeRunner:
    """Stand-in for ``subprocess.run`` that answers ffmpeg/ffprobe probes."""

    def __init__(
        self,
        *,
        filters: str = ASS_FILTERS,
        encoders: str = ENCODERS,
        missing: bool = False,
    ) -> None:
        self.filters = filters
        self.encoders = encoders
        self.missing = missing
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if self.missing:
            raise FileNotFoundError(args[0])
        if args[1:] == ["-version"]:
            return subprocess.CompletedProcess(args, 0, f"{Path(args[0]).name} version 6.1.1\n", "")
        if args[1:] == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "2026.12.12\n", "")
        if args[1:] == ["-hide_banner", "-filters"]:
            return subprocess.CompletedProcess(args, 0, self.filters, "")
        if args[1:] == ["-hide_banner", "-encoders"]:
            return subprocess.CompletedProcess(args, 0, self.encoders, "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected arguments")


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "data_dir": tmp_path / "data",
        "secret_key": "test-secret",
        "ffmpeg_bin": FFMPEG,
        "ffprobe_bin": FFPROBE,
        "ass_font": "Noto Sans CJK SC",
    }
    values.update(overrides)
    return Settings(**values)


def _font_dir(tmp_path: Path, *names: str) -> list[Path]:
    root = tmp_path / "fonts"
    root.mkdir(parents=True, exist_ok=True)
    for name in names:
        (root / name).write_bytes(b"font")
    return [root]


def _check_kwargs(tmp_path: Path, runner: Any, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "runner": runner,
        "platform": "linux",
        "registry_entries": [],
        "cuda_probe": lambda: False,
        "ytdlp_probe": lambda: (True, "2026.12.12"),
        "disk_usage_probe": lambda _path: (100 * GIB, 90 * GIB, 10 * GIB),
        "memory_probe": lambda: (16 * GIB, 8 * GIB),
    }
    if "font_dirs" not in overrides:
        values["font_dirs"] = _font_dir(tmp_path, "NotoSansCJK-Regular.ttc")
    values.update(overrides)
    return values


def _by_name(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in report["checks"]}


def test_collect_checks_reports_all_checks_and_passes(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), cuda_probe=lambda: True),
    )

    checks = _by_name(report)
    assert report["ok"] is True
    assert report["required_failures"] == []
    assert report["warnings"] == []
    assert set(checks) == {
        "ffmpeg",
        "ffprobe",
        "libass",
        "libx264",
        "yt_dlp",
        "data_dir_writable",
        "disk",
        "memory",
        "font",
        "cpu",
        "cuda",
        "nvenc",
        "videotoolbox",
    }
    for name in (
        "ffmpeg",
        "ffprobe",
        "libass",
        "libx264",
        "yt_dlp",
        "data_dir_writable",
        "disk",
        "memory",
        "font",
    ):
        assert checks[name]["ok"] is True, name
        assert checks[name]["required"] is True, name
    assert checks["font"]["value"]["found"] == "Noto Sans CJK SC"
    assert checks["font"]["value"]["fallback"] is False
    for name in ("cpu", "cuda", "nvenc", "videotoolbox"):
        assert checks[name]["required"] is False, name
        assert checks[name]["ok"] is True, name
    assert checks["cpu"]["label"] == "CPU"
    assert checks["cpu"]["source"] == "system"
    assert checks["cpu"]["path"] is None
    assert checks["cpu"]["detail"] == ""
    assert set(checks["cpu"]["value"]) == {"logical_cores", "recommended_threads"}
    assert checks["cpu"]["value"]["logical_cores"] >= 1
    assert checks["cpu"]["value"]["recommended_threads"] >= 1
    assert checks["ffmpeg"]["value"] == "6.1.1"
    assert checks["ffmpeg"]["path"] == FFMPEG
    assert checks["ffmpeg"]["source"] == "env"
    assert checks["ffprobe"]["value"] == "6.1.1"
    assert checks["ffprobe"]["path"] == FFPROBE
    assert checks["ffprobe"]["source"] == "env"
    assert checks["yt_dlp"]["value"] == "2026.12.12"
    for item in checks.values():
        assert {"name", "label", "ok", "required", "value", "detail", "path", "source"} <= set(item)


def test_optional_gpu_checks_do_not_fail_the_run(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(encoders=CPU_ONLY_ENCODERS)),
    )

    checks = _by_name(report)
    assert report["ok"] is True
    for name in ("cuda", "nvenc", "videotoolbox"):
        assert checks[name]["ok"] is False, name
        assert checks[name]["required"] is False, name


def test_missing_ffmpeg_binaries_fail_required_checks(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(settings, **_check_kwargs(tmp_path, FakeRunner(missing=True)))

    checks = _by_name(report)
    assert report["ok"] is False
    for name in ("ffmpeg", "ffprobe", "libass", "libx264"):
        assert checks[name]["ok"] is False, name
        assert name in report["required_failures"]
    for name in ("nvenc", "videotoolbox"):
        assert checks[name]["ok"] is False, name
        assert checks[name]["required"] is False, name
    assert checks["data_dir_writable"]["ok"] is True
    assert checks["font"]["ok"] is True


def test_missing_libass_and_x264_are_required_failures(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    runner = FakeRunner(filters=NO_ASS_FILTERS, encoders=CPU_ONLY_ENCODERS)
    report = collect_checks(settings, **_check_kwargs(tmp_path, runner, cuda_probe=lambda: True))

    checks = _by_name(report)
    assert report["ok"] is False
    assert checks["libass"]["ok"] is False
    assert checks["libx264"]["ok"] is True
    assert report["required_failures"] == ["libass"]

    no_x264 = FakeRunner(
        filters=ASS_FILTERS,
        encoders="Encoders:\n V....D h264_nvenc           NVIDIA NVENC H.264 encoder\n",
    )
    report = collect_checks(settings, **_check_kwargs(tmp_path, no_x264))
    checks = _by_name(report)
    assert checks["libass"]["ok"] is True
    assert checks["libx264"]["ok"] is False
    assert "libx264" in report["required_failures"]


def test_low_disk_and_memory_fail(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(),
            disk_usage_probe=lambda _path: (100 * GIB, 100 * GIB, 1024),
            memory_probe=lambda: (4 * GIB, 1024),
        ),
    )

    checks = _by_name(report)
    assert report["ok"] is False
    assert checks["disk"]["ok"] is False
    assert checks["memory"]["ok"] is False
    assert set(report["required_failures"]) == {"disk", "memory"}


def test_missing_ytdlp_fails(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(),
            ytdlp_probe=lambda: (False, "not installed"),
        ),
    )

    checks = _by_name(report)
    assert report["ok"] is False
    assert checks["yt_dlp"]["ok"] is False
    assert report["required_failures"] == ["yt_dlp"]


def test_font_fallback_warns_but_passes(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(),
            font_dirs=_font_dir(tmp_path, "wqy-zenhei.ttc"),
        ),
    )

    checks = _by_name(report)
    assert report["ok"] is True
    assert checks["font"]["ok"] is True
    assert checks["font"]["value"]["configured"] == "Noto Sans CJK SC"
    assert checks["font"]["value"]["found"] == "WenQuanYi Zen Hei"
    assert checks["font"]["value"]["fallback"] is True
    assert any("falling back" in warning for warning in report["warnings"])


def test_missing_font_fails(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), font_dirs=[]),
    )

    checks = _by_name(report)
    assert report["ok"] is False
    assert checks["font"]["ok"] is False
    assert checks["font"]["value"]["found"] is None
    assert report["required_failures"] == ["font"]


def test_data_dir_not_writable_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)

    def _fail(self: Settings) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Settings, "ensure_dirs", _fail)
    report = collect_checks(settings, **_check_kwargs(tmp_path, FakeRunner()))

    checks = _by_name(report)
    assert checks["data_dir_writable"]["ok"] is False
    assert "data_dir_writable" in report["required_failures"]


@pytest.mark.parametrize("overall", [True, False])
def test_run_check_prints_json_and_returns_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    overall: bool,
) -> None:
    report = {"ok": overall, "checks": [], "required_failures": [], "warnings": []}
    monkeypatch.setattr(cli, "collect_checks", lambda _settings: report)

    code = cli._run_check(_settings(tmp_path))

    payload = json.loads(capsys.readouterr().out)
    assert payload == report
    assert code == (0 if overall else 1)


def test_find_font_linux_noto_file(tmp_path: Path) -> None:
    fonts = _font_dir(tmp_path, "NotoSansCJK-Regular.ttc")

    match = find_installed_font(
        "Noto Sans CJK SC", platform="linux", font_dirs=fonts, registry_entries=[]
    )

    assert match is not None
    assert match.family == "Noto Sans CJK SC"
    assert match.path.endswith("NotoSansCJK-Regular.ttc")


def test_find_font_linux_nested_directory(tmp_path: Path) -> None:
    nested = tmp_path / "fonts" / "opentype" / "noto"
    nested.mkdir(parents=True)
    (nested / "NotoSansCJK-Regular.ttc").write_bytes(b"font")

    match = find_installed_font(
        "Noto Sans CJK SC",
        platform="linux",
        font_dirs=[tmp_path / "fonts"],
        registry_entries=[],
    )

    assert match is not None
    assert match.family == "Noto Sans CJK SC"


def test_find_font_linux_fallback_wqy(tmp_path: Path) -> None:
    fonts = _font_dir(tmp_path, "wqy-zenhei.ttc")

    match = find_installed_font(
        "Noto Sans CJK SC", platform="linux", font_dirs=fonts, registry_entries=[]
    )

    assert match is not None
    assert match.family == "WenQuanYi Zen Hei"


def test_find_font_windows_registry(tmp_path: Path) -> None:
    match = find_installed_font(
        "Microsoft YaHei",
        platform="win32",
        font_dirs=[],
        registry_entries=[("Microsoft YaHei & Microsoft YaHei UI (TrueType)", "msyh.ttc")],
    )

    assert match is not None
    assert match.family == "Microsoft YaHei"
    assert match.path == "msyh.ttc"


def test_find_font_windows_font_directory(tmp_path: Path) -> None:
    fonts = _font_dir(tmp_path, "msyh.ttc")

    match = find_installed_font(
        "Microsoft YaHei", platform="win32", font_dirs=fonts, registry_entries=[]
    )

    assert match is not None
    assert match.family == "Microsoft YaHei"
    assert match.path.endswith("msyh.ttc")


def test_find_font_macos_pingfang(tmp_path: Path) -> None:
    fonts = _font_dir(tmp_path, "PingFang.ttc")

    match = find_installed_font(
        "PingFang SC", platform="darwin", font_dirs=fonts, registry_entries=[]
    )

    assert match is not None
    assert match.family == "PingFang SC"


def test_find_font_respects_configured_override(tmp_path: Path) -> None:
    fonts = _font_dir(tmp_path, "SourceHanSansSC-Regular.otf")

    match = find_installed_font(
        "Source Han Sans SC", platform="linux", font_dirs=fonts, registry_entries=[]
    )

    assert match is not None
    assert match.family == "Source Han Sans SC"


def test_find_font_returns_none_when_absent(tmp_path: Path) -> None:
    fonts = _font_dir(tmp_path, "DejaVuSans.ttf")

    match = find_installed_font(
        "Noto Sans CJK SC", platform="linux", font_dirs=fonts, registry_entries=[]
    )

    assert match is None


def test_default_probes_report_local_environment(tmp_path: Path) -> None:
    assert cli._memory_probe()[0] > 0
    usage = cli._disk_usage_probe(tmp_path)
    assert usage[0] > 0 and usage[2] > 0
    installed, version = cli._ytdlp_probe()
    assert installed is True
    assert version


def _compose_services() -> dict[str, Any]:
    """Load the Compose services that back the documented Docker deployment."""

    path = Path(__file__).resolve().parents[1] / "docker-compose.yml"
    compose = yaml.safe_load(path.read_text(encoding="utf-8"))
    return compose["services"]


def _compose_env_value(value: Any) -> str:
    """Resolve a ``${VAR:-default}`` reference to its default for manifest checks."""

    text = "" if value is None else str(value)
    if text.startswith("${") and text.endswith("}") and ":-" in text:
        return text[2:-1].split(":-", 1)[1]
    return text


def _service_settings(tmp_path: Path, service: dict[str, Any]) -> Settings:
    """Build Settings from the image ENV defaults plus one Compose service environment."""

    env = {
        "VIDTRANS_DATA_DIR": "/data",
        "VIDTRANS_HOST": "0.0.0.0",
        "VIDTRANS_PORT": "8080",
        "VIDTRANS_WEB_DIST_DIR": "/app/web/dist",
    }
    for key, raw in service.get("environment", {}).items():
        env[key] = _compose_env_value(raw)
    values: dict[str, Any] = {
        key.removeprefix("VIDTRANS_").lower(): value
        for key, value in env.items()
        if key.startswith("VIDTRANS_")
    }
    values["data_dir"] = tmp_path / "data"
    return Settings(_env_file=None, **values)


def test_docker_compose_deployment_invariants() -> None:
    services = _compose_services()
    workers = [
        name
        for name, service in services.items()
        if service.get("command") == ["vidtrans", "worker"]
    ]

    assert workers == ["worker"]
    api = services["api"]
    worker = services["worker"]
    assert api["command"] == ["vidtrans", "serve", "--no-worker"]
    assert api["ports"] == ["127.0.0.1:${VIDTRANS_PORT:-8080}:8080"]
    assert api["environment"]["VIDTRANS_WEB_DIST_DIR"] == "/app/web/dist"
    assert worker["depends_on"]["api"]["condition"] == "service_healthy"
    # The image healthcheck probes the API port; the worker serves no HTTP.
    assert worker.get("healthcheck", {}).get("disable") is True
    assert api["volumes"] == worker["volumes"] == ["vidtrans-data:/data"]


def test_docker_compose_services_satisfy_settings_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in list(os.environ):
        if key.startswith("VIDTRANS_"):
            monkeypatch.delenv(key, raising=False)
    services = _compose_services()
    for name in ("api", "worker"):
        settings = _service_settings(tmp_path, services[name])
        assert settings.data_path == (tmp_path / "data").resolve()


@pytest.fixture(scope="module")
def check_env() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / "check_env.py"
    spec = importlib.util.spec_from_file_location("check_env_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_check_env_uses_uv_when_available(
    check_env: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def _run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(
        check_env.shutil, "which", lambda name: "/usr/local/bin/uv" if name == "uv" else None
    )
    monkeypatch.setattr(check_env.subprocess, "run", _run)

    assert check_env.main() == 0
    command, kwargs = calls[0]
    assert command == ["/usr/local/bin/uv", "run", "vidtrans", "check"]
    assert Path(kwargs["cwd"]) == check_env.ROOT
    assert capsys.readouterr().err == ""


def test_check_env_falls_back_to_python_without_uv(
    check_env: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def _run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(check_env.shutil, "which", lambda _name: None)
    monkeypatch.setattr(check_env, "_fallback_python", lambda: sys.executable)
    monkeypatch.setattr(check_env.subprocess, "run", _run)

    assert check_env.main() == 0
    command, kwargs = calls[0]
    assert command == [sys.executable, "-m", "vidtrans.cli", "check"]
    env = kwargs["env"]
    assert str(check_env.ROOT / "src") in env["PYTHONPATH"].split(check_env.os.pathsep)
    assert "uv" in capsys.readouterr().err


def test_check_env_propagates_exit_code(
    check_env: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check_env.shutil, "which", lambda _name: "/usr/bin/uv")
    monkeypatch.setattr(
        check_env.subprocess,
        "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(command, 3),
    )

    assert check_env.main() == 3


def test_check_env_handles_launch_failure(
    check_env: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(check_env.shutil, "which", lambda _name: "/usr/bin/uv")

    def _fail(_command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("uv")

    monkeypatch.setattr(check_env.subprocess, "run", _fail)

    assert check_env.main() == 127
    assert "failed to launch" in capsys.readouterr().err


def test_collect_checks_executes_resolved_ytdlp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    fake_ytdlp = tmp_path / "yt-dlp"
    fake_ytdlp.write_text("fake")
    monkeypatch.setenv("VIDTRANS_YTDLP", str(fake_ytdlp))
    runner = FakeRunner()
    kwargs = _check_kwargs(tmp_path, runner)
    del kwargs["ytdlp_probe"]

    report = collect_checks(settings, **kwargs)

    checks = _by_name(report)
    assert checks["yt_dlp"]["ok"] is True
    assert checks["yt_dlp"]["value"] == "2026.12.12"
    assert checks["yt_dlp"]["path"] == str(fake_ytdlp)
    assert checks["yt_dlp"]["source"] == "env"
    assert [str(fake_ytdlp), "--version"] in runner.calls


def test_collect_checks_fails_when_resolved_ytdlp_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    broken_ytdlp = tmp_path / "broken-yt-dlp"
    broken_ytdlp.write_text("broken")
    monkeypatch.setenv("VIDTRANS_YTDLP", str(broken_ytdlp))

    class FailingYtDlpRunner(FakeRunner):
        def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            self.calls.append(list(args))
            if args[1:] == ["--version"]:
                return subprocess.CompletedProcess(args, 1, "", "yt-dlp exploded")
            return super().__call__(args, **kwargs)

    runner = FailingYtDlpRunner()
    kwargs = _check_kwargs(tmp_path, runner)
    del kwargs["ytdlp_probe"]

    report = collect_checks(settings, **kwargs)

    checks = _by_name(report)
    assert checks["yt_dlp"]["ok"] is False
    assert "yt-dlp exploded" in checks["yt_dlp"]["detail"]
    assert "yt_dlp" in report["required_failures"]
    assert [str(broken_ytdlp), "--version"] in runner.calls


def test_cpu_check_reports_logical_cores_and_is_optional(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(cli.os, "cpu_count", lambda: 8)
    report = collect_checks(settings, **_check_kwargs(tmp_path, FakeRunner()))

    checks = _by_name(report)
    assert checks["cpu"] == {
        "name": "cpu",
        "label": "CPU",
        "ok": True,
        "required": False,
        "applicable": True,
        "value": {"logical_cores": 8, "recommended_threads": 7},
        "detail": "",
        "path": None,
        "source": "system",
        "repair": None,
    }
    assert "cpu" not in report["required_failures"]

    monkeypatch.setattr(cli.os, "cpu_count", lambda: None)
    checks = _by_name(collect_checks(settings, **_check_kwargs(tmp_path, FakeRunner())))
    assert checks["cpu"]["value"] == {"logical_cores": 1, "recommended_threads": 1}


def test_checks_include_applicability_and_repair_fields(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), cuda_probe=lambda: True),
    )

    checks = _by_name(report)
    for item in checks.values():
        assert isinstance(item["applicable"], bool)
        assert "repair" in item
        assert item["repair"] is None  # passing checks need no repair
    assert checks["videotoolbox"]["ok"] is True
    assert checks["videotoolbox"]["applicable"] is False  # linux host
    assert checks["nvenc"]["ok"] is True
    assert checks["nvenc"]["applicable"] is True
    assert checks["cuda"]["ok"] is True
    assert checks["cuda"]["applicable"] is True


def test_non_applicable_checks_do_not_create_failures(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(encoders=CPU_ONLY_ENCODERS),
            cuda_probe=lambda: False,
        ),
    )

    checks = _by_name(report)
    assert report["ok"] is True
    assert report["required_failures"] == []
    for name in ("cuda", "nvenc", "videotoolbox"):
        assert checks[name]["ok"] is False, name
        assert checks[name]["applicable"] is False, name
        assert checks[name]["repair"] is None, name


def test_failed_checks_advertise_actionable_repairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ass_font="Noto Sans CJK SC",
    )
    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    monkeypatch.setattr(resolver, "_repo_root", lambda: tmp_path / "repo")

    report = collect_checks(
        settings,
        runner=FakeRunner(missing=True),
        env={},
        platform="linux",
        registry_entries=[],
        font_dirs=[],
        cuda_probe=lambda: False,
        ytdlp_probe=lambda: (False, "not installed"),
        disk_usage_probe=lambda _path: (100 * GIB, 100 * GIB, 1024),
        memory_probe=lambda: (4 * GIB, 1024),
    )

    checks = _by_name(report)
    for name in ("ffmpeg", "ffprobe", "libass", "libx264"):
        repair = checks[name]["repair"]
        assert repair is not None, name
        assert repair["kind"] == "install_tool", name
        assert repair["target"] == "ffmpeg", name
    ytdlp_repair = checks["yt_dlp"]["repair"]
    assert ytdlp_repair is not None
    assert ytdlp_repair["kind"] == "install_tool"
    assert ytdlp_repair["target"] == "yt-dlp"
    font_repair = checks["font"]["repair"]
    assert font_repair is not None
    assert font_repair["kind"] == "download_font"
    assert font_repair["target"] == "Noto Sans CJK SC"
    for name in ("disk", "memory"):
        repair = checks[name]["repair"]
        assert repair is not None, name
        assert repair["kind"] == "manual"
        assert repair["hint"], name
    for name in ("cuda", "nvenc", "videotoolbox"):
        assert checks[name]["repair"] is None, name
    assert set(checks["yt_dlp"]["repair"]) == {"kind", "label", "target", "hint"}
    assert set(report["required_failures"]) == {
        "ffmpeg",
        "ffprobe",
        "libass",
        "libx264",
        "yt_dlp",
        "disk",
        "memory",
        "font",
    }


def test_env_override_blocks_tool_repair_with_manual_hint(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)  # ffmpeg_bin/ffprobe_bin settings overrides
    fake_ytdlp = tmp_path / "fake-ytdlp"
    fake_ytdlp.write_bytes(b"fake")

    class FailingRunner(FakeRunner):
        def __call__(
            self, args: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            self.calls.append(list(args))
            return subprocess.CompletedProcess(args, 1, "", "broken binary")

    env = {"VIDTRANS_YTDLP": str(fake_ytdlp)}
    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FailingRunner(),
            env=env,
            ytdlp_probe=None,
        ),
    )

    checks = _by_name(report)
    for name in ("ffmpeg", "ffprobe", "libass", "libx264"):
        repair = checks[name]["repair"]
        assert repair is not None, name
        assert repair["kind"] == "manual", name
        assert "覆盖" in repair["hint"], name
    ytdlp_repair = checks["yt_dlp"]["repair"]
    assert ytdlp_repair is not None
    assert ytdlp_repair["kind"] == "manual"
    assert "覆盖" in ytdlp_repair["hint"]
    assert checks["yt_dlp"]["source"] == "env"


def test_darwin_videotoolbox_repair_depends_on_ffmpeg_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    monkeypatch.setattr(resolver, "_repo_root", lambda: tmp_path / "repo")
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ass_font="Noto Sans CJK SC",
    )

    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(encoders=CPU_ONLY_ENCODERS),
            platform="darwin",
            env={},
        ),
    )
    checks = _by_name(report)
    vt = checks["videotoolbox"]
    assert vt["ok"] is False
    assert vt["applicable"] is True
    assert vt["repair"] is not None
    assert vt["repair"]["kind"] == "install_tool"
    assert vt["repair"]["target"] == "ffmpeg"

    # An env/config override cannot be fixed by installing a managed ffmpeg.
    override_settings = _settings(tmp_path)
    override_report = collect_checks(
        override_settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(encoders=CPU_ONLY_ENCODERS),
            platform="darwin",
            env={},
        ),
    )
    override_vt = _by_name(override_report)["videotoolbox"]
    assert override_vt["applicable"] is True
    assert override_vt["repair"] is not None
    assert override_vt["repair"]["kind"] == "manual"


def test_darwin_videotoolbox_with_managed_ffmpeg_is_manual(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ass_font="Noto Sans CJK SC",
    )
    platform = catalog.platform_key()
    ffmpeg_name = catalog.binary_name("ffmpeg", platform)
    ffprobe_name = catalog.binary_name("ffprobe", platform)
    managed_dir = settings.data_path / "runtimes" / "ffmpeg" / "b6.1.1"
    managed_dir.mkdir(parents=True)
    ffmpeg_path = managed_dir / ffmpeg_name
    ffprobe_path = managed_dir / ffprobe_name
    ffmpeg_path.write_bytes(b"fake")
    ffprobe_path.write_bytes(b"fake")
    monkeypatch.setattr(
        "vidtrans.cli.resolve_ffmpeg",
        lambda *a, **k: ResolvedTool(
            tool="ffmpeg",
            source="managed",
            path=str(ffmpeg_path),
            command=(str(ffmpeg_path),),
            ok=True,
        ),
    )
    monkeypatch.setattr(
        "vidtrans.cli.resolve_ffprobe",
        lambda *a, **k: ResolvedTool(
            tool="ffprobe",
            source="managed",
            path=str(ffprobe_path),
            command=(str(ffprobe_path),),
            ok=True,
        ),
    )

    report = collect_checks(
        settings,
        **_check_kwargs(
            tmp_path,
            FakeRunner(encoders=CPU_ONLY_ENCODERS),
            platform="darwin",
            env={},
        ),
    )
    vt = _by_name(report)["videotoolbox"]
    assert vt["repair"] is not None
    assert vt["repair"]["kind"] == "manual"


def test_failed_data_dir_advertises_ensure_dir_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)

    def _fail(self: Settings) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Settings, "ensure_dirs", _fail)
    report = collect_checks(settings, **_check_kwargs(tmp_path, FakeRunner()))

    check = _by_name(report)["data_dir_writable"]
    assert check["ok"] is False
    assert check["repair"] == {
        "kind": "ensure_dir",
        "label": "创建数据目录",
        "target": None,
        "hint": None,
    }


def _install_fake_managed_font(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    payload: bytes = b"managed-font-payload",
) -> Path:
    """Register a tiny pinned managed font fixture under ``<data>/fonts``."""

    import hashlib

    spec = catalog.FontSpec(
        name="NotoSansCJKsc-Regular.otf",
        family="Noto Sans CJK SC",
        url="https://raw.githubusercontent.com/test/font.otf",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        license="OFL-1.1",
    )
    monkeypatch.setattr(catalog, "MANAGED_FONT", spec)
    fonts_dir = settings.data_path / "fonts"
    fonts_dir.mkdir(parents=True, exist_ok=True)
    font_path = fonts_dir / spec.name
    font_path.write_bytes(payload)
    (fonts_dir / ".complete.json").write_text(
        json.dumps(
            {
                "name": spec.name,
                "family": spec.family,
                "sha256": spec.sha256,
                "size_bytes": spec.size_bytes,
                "license": spec.license,
            }
        ),
        encoding="utf-8",
    )
    return font_path


def test_managed_font_directory_is_scanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    font_path = _install_fake_managed_font(settings, monkeypatch)

    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), font_dirs=[]),
    )

    checks = _by_name(report)
    assert checks["font"]["ok"] is True
    assert checks["font"]["value"]["found"] == "Noto Sans CJK SC"
    assert checks["font"]["value"]["path"] == str(font_path)
    assert checks["font"]["value"]["fallback"] is False
    assert checks["font"]["repair"] is None


def test_corrupted_managed_font_fails_check_and_advertises_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    font_path = _install_fake_managed_font(settings, monkeypatch)
    font_path.write_bytes(b"X" * font_path.stat().st_size)

    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), font_dirs=[]),
    )

    checks = _by_name(report)
    font = checks["font"]
    assert font["ok"] is False
    assert "SHA-256" in font["detail"]
    assert "font" in report["required_failures"]
    assert font["repair"] is not None
    assert font["repair"]["kind"] == "download_font"
    assert font["repair"]["target"] == "Noto Sans CJK SC"


def test_corrupt_managed_font_falls_back_to_platform_font(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    font_path = _install_fake_managed_font(settings, monkeypatch)
    font_path.write_bytes(b"X" * font_path.stat().st_size)
    fallback_dir = tmp_path / "platform-fonts"
    fallback_dir.mkdir()
    (fallback_dir / "WenQuanYiZenHei.ttf").write_bytes(b"fallback")

    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), font_dirs=[fallback_dir]),
    )

    font = _by_name(report)["font"]
    assert font["ok"] is True
    assert font["value"]["found"] == "WenQuanYi Zen Hei"
    assert font["value"]["fallback"] is True
    assert font["repair"] is None
    assert "font" not in report["required_failures"]

def test_managed_font_without_manifest_fails_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    font_path = _install_fake_managed_font(settings, monkeypatch)
    (settings.data_path / "fonts" / ".complete.json").unlink()

    report = collect_checks(
        settings,
        **_check_kwargs(tmp_path, FakeRunner(), font_dirs=[]),
    )

    font = _by_name(report)["font"]
    assert font["ok"] is False
    assert "manifest" in font["detail"]
    assert font["repair"] is not None
    assert font["repair"]["kind"] == "download_font"
    assert font_path.exists()  # corrupt/unregistered file is left for repair


def test_collect_checks_probes_each_binary_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    fake_ytdlp = tmp_path / "fake-ytdlp"
    fake_ytdlp.write_bytes(b"fake")
    runner = FakeRunner()

    report = collect_checks(
        settings,
        runner=runner,
        env={"VIDTRANS_YTDLP": str(fake_ytdlp)},
        platform="linux",
        font_dirs=_font_dir(tmp_path, "NotoSansCJK-Regular.ttc"),
        registry_entries=[],
        cuda_probe=lambda: False,
        disk_usage_probe=lambda _path: (100 * GIB, 90 * GIB, 10 * GIB),
        memory_probe=lambda: (16 * GIB, 8 * GIB),
    )

    assert report["ok"] is True
    assert Counter(tuple(call) for call in runner.calls) == {
        (FFMPEG, "-version"): 1,
        (FFPROBE, "-version"): 1,
        (FFMPEG, "-hide_banner", "-filters"): 1,
        (FFMPEG, "-hide_banner", "-encoders"): 1,
        (str(fake_ytdlp), "--version"): 1,
    }


def test_dev_ytdlp_uses_metadata_without_spawning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    dev = ResolvedTool(
        tool="yt-dlp",
        source="dev",
        path=sys.executable,
        command=(sys.executable, "-m", "yt_dlp"),
        ok=True,
    )
    monkeypatch.setattr(cli, "resolve_ytdlp", lambda *a, **k: dev)
    monkeypatch.setattr(resolver, "bundled_ytdlp_version", lambda: "2099.01.01")
    runner = FakeRunner()

    report = collect_checks(
        settings,
        runner=runner,
        env={},
        platform="linux",
        font_dirs=_font_dir(tmp_path, "NotoSansCJK-Regular.ttc"),
        registry_entries=[],
        cuda_probe=lambda: False,
        disk_usage_probe=lambda _path: (100 * GIB, 90 * GIB, 10 * GIB),
        memory_probe=lambda: (16 * GIB, 8 * GIB),
    )

    assert _by_name(report)["yt_dlp"]["value"] == "2099.01.01"
    assert not any(call[-1] == "--version" for call in runner.calls)


def test_independent_probes_run_concurrently(tmp_path: Path) -> None:
    barrier = threading.Barrier(2, timeout=5)

    def ytdlp_probe() -> tuple[bool, str]:
        barrier.wait()
        return True, "2026.12.12"

    def cuda_probe() -> bool:
        barrier.wait()
        return False

    report = collect_checks(
        _settings(tmp_path),
        **_check_kwargs(
            tmp_path,
            FakeRunner(),
            ytdlp_probe=ytdlp_probe,
            cuda_probe=cuda_probe,
        ),
    )

    assert report["ok"] is True


def test_injected_probe_executor_is_used(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    submitted: list[Any] = []

    class RecordingExecutor(ThreadPoolExecutor):
        def submit(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
            submitted.append(fn)
            return super().submit(fn, *args, **kwargs)

    with RecordingExecutor(max_workers=3) as executor:
        report = collect_checks(
            _settings(tmp_path),
            **_check_kwargs(tmp_path, FakeRunner()),
            probe_executor=executor,
        )
        assert executor.submit(lambda: 42).result() == 42

    assert report["ok"] is True
    assert submitted


def _force_missing_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Make resolver report every tool as missing (no PATH/repo/dev fallback)."""

    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    monkeypatch.setattr(resolver, "_repo_root", lambda: tmp_path / "repo")
    monkeypatch.setattr(
        resolver,
        "_from_dev",
        lambda tool: ResolvedTool(
            tool=tool,
            source="missing",
            path=None,
            command=(),
            ok=False,
            message=f"{tool} not found",
        ),
    )


class _FailingAllRunner(FakeRunner):
    def __call__(
        self, args: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        return subprocess.CompletedProcess(args, 1, "", "broken binary")


def test_ffprobe_override_blocks_only_ffprobe_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _force_missing_tools(monkeypatch, tmp_path)
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ass_font="Noto Sans CJK SC",
    )
    fake_ffprobe = tmp_path / "ffprobe-env"
    fake_ffprobe.write_bytes(b"fake")

    report = collect_checks(
        settings,
        runner=_FailingAllRunner(),
        env={"VIDTRANS_FFPROBE": str(fake_ffprobe)},
        platform="linux",
        font_dirs=_font_dir(tmp_path, "NotoSansCJK-Regular.ttc"),
        registry_entries=[],
        cuda_probe=lambda: False,
        ytdlp_probe=lambda: (True, "2026.12.12"),
        disk_usage_probe=lambda _path: (100 * GIB, 90 * GIB, 10 * GIB),
        memory_probe=lambda: (16 * GIB, 8 * GIB),
    )

    checks = _by_name(report)
    ffprobe_repair = checks["ffprobe"]["repair"]
    assert checks["ffprobe"]["source"] == "env"
    assert ffprobe_repair is not None
    assert ffprobe_repair["kind"] == "manual"
    assert "ffprobe" in ffprobe_repair["hint"]
    for name in ("ffmpeg", "libass", "libx264"):
        repair = checks[name]["repair"]
        assert repair is not None, name
        assert repair["kind"] == "install_tool", name
        assert repair["target"] == "ffmpeg", name


def test_ffmpeg_override_does_not_block_ffprobe_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _force_missing_tools(monkeypatch, tmp_path)
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ass_font="Noto Sans CJK SC",
    )
    fake_ffmpeg = tmp_path / "ffmpeg-env"
    fake_ffmpeg.write_bytes(b"fake")

    report = collect_checks(
        settings,
        runner=_FailingAllRunner(),
        env={"VIDTRANS_FFMPEG": str(fake_ffmpeg)},
        platform="linux",
        font_dirs=_font_dir(tmp_path, "NotoSansCJK-Regular.ttc"),
        registry_entries=[],
        cuda_probe=lambda: False,
        ytdlp_probe=lambda: (True, "2026.12.12"),
        disk_usage_probe=lambda _path: (100 * GIB, 90 * GIB, 10 * GIB),
        memory_probe=lambda: (16 * GIB, 8 * GIB),
    )

    checks = _by_name(report)
    assert checks["ffmpeg"]["source"] == "env"
    assert checks["ffmpeg"]["repair"]["kind"] == "manual"
    assert "ffmpeg" in checks["ffmpeg"]["repair"]["hint"]
    assert checks["ffprobe"]["source"] == "missing"
    ffprobe_repair = checks["ffprobe"]["repair"]
    assert ffprobe_repair is not None
    assert ffprobe_repair["kind"] == "install_tool"
    assert ffprobe_repair["target"] == "ffmpeg"
    for name in ("libass", "libx264"):
        assert checks[name]["repair"]["kind"] == "manual", name


def test_nvenc_requires_cuda_gpu_and_reports_missing_encoder(
    tmp_path: Path,
) -> None:
    report = collect_checks(
        _settings(tmp_path),
        **_check_kwargs(
            tmp_path,
            FakeRunner(encoders=CPU_ONLY_ENCODERS),
            cuda_probe=lambda: True,
        ),
    )

    checks = _by_name(report)
    assert checks["cuda"]["ok"] is True
    assert checks["cuda"]["applicable"] is True
    nvenc = checks["nvenc"]
    assert nvenc["ok"] is False
    assert nvenc["applicable"] is True
    assert nvenc["repair"] is not None
    assert nvenc["repair"]["kind"] == "manual"
    assert nvenc["repair"]["hint"]
    assert "nvenc" not in report["required_failures"]


def test_cuda_probe_failure_is_applicable_and_manual(
    tmp_path: Path,
) -> None:
    def failing_probe() -> bool:
        raise RuntimeError("cuda driver unavailable")

    report = collect_checks(
        _settings(tmp_path),
        **_check_kwargs(
            tmp_path,
            FakeRunner(encoders=CPU_ONLY_ENCODERS),
            cuda_probe=failing_probe,
        ),
    )

    checks = _by_name(report)
    cuda = checks["cuda"]
    assert cuda["ok"] is False
    assert cuda["applicable"] is True
    assert "cuda driver unavailable" in cuda["detail"]
    assert cuda["repair"] is not None
    assert cuda["repair"]["kind"] == "manual"
    assert cuda["repair"]["hint"]
    assert checks["nvenc"]["applicable"] is False
    assert checks["nvenc"]["ok"] is False
    assert "cuda" not in report["required_failures"]


def test_resolve_subtitle_font_uses_managed_noto_when_system_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    font_path = _install_fake_managed_font(settings, monkeypatch)
    monkeypatch.setattr(cli, "_platform_font_dirs", lambda _platform: [])

    match = cli.resolve_subtitle_font(settings)

    assert match is not None
    assert match.family == "Noto Sans CJK SC"
    assert match.path == str(font_path)

"""Environment status/preflight payload tests."""

from __future__ import annotations

import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from vidtrans import cli
from vidtrans.config import Settings
from vidtrans.runtime import catalog, status
from vidtrans.runtime.state import InstalledVersion, RuntimeState, save_state

ASS_FILTERS = """Filters:
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
"""
ENCODERS = """Encoders:
 V..... libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10
"""


class FakeRunner:
    """Answer version/list probes for environment status tests."""

    def __init__(self, *, fail_ffprobe: bool = False) -> None:
        self.fail_ffprobe = fail_ffprobe
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if args[1:] == ["--version"]:
            return subprocess.CompletedProcess(args, 0, "2026.12.12\n", "")
        if args[1:] == ["-version"]:
            if self.fail_ffprobe and Path(args[0]).name.startswith("ffprobe"):
                return subprocess.CompletedProcess(args, 1, "", "ffprobe broken")
            return subprocess.CompletedProcess(args, 0, f"{Path(args[0]).name} version 6.1.1\n", "")
        if args[1:] == ["-hide_banner", "-filters"]:
            return subprocess.CompletedProcess(args, 0, ASS_FILTERS, "")
        if args[1:] == ["-hide_banner", "-encoders"]:
            return subprocess.CompletedProcess(args, 0, ENCODERS, "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected")


def _report(
    *, optional_ok: bool = False, optional_applicable: bool = True
) -> dict[str, Any]:
    return {
        "ok": True,
        "required_failures": [],
        "warnings": [],
        "checks": [
            {
                "name": "ffmpeg",
                "label": "ffmpeg",
                "ok": True,
                "required": True,
                "applicable": True,
                "value": "6.1.1",
                "detail": "",
                "path": "/fake/ffmpeg",
                "source": "env",
                "repair": None,
            },
            {
                "name": "cuda",
                "label": "CUDA",
                "ok": optional_ok,
                "required": False,
                "applicable": optional_applicable,
                "value": optional_ok,
                "detail": "" if optional_ok else "no cuda",
                "path": None,
                "source": "path" if optional_ok else "missing",
                "repair": None,
            },
        ],
    }


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", secret_key="test")


def test_status_matches_contract_and_probes_resolved_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    fake_ytdlp = fake_dir / "yt-dlp"
    fake_ffmpeg = fake_dir / "ffmpeg"
    fake_ffprobe = fake_dir / "ffprobe"
    for fake_file in (fake_ytdlp, fake_ffmpeg, fake_ffprobe):
        fake_file.write_text("fake")
    env = {
        "VIDTRANS_YTDLP": str(fake_ytdlp),
        "VIDTRANS_FFMPEG": str(fake_ffmpeg),
        "VIDTRANS_FFPROBE": str(fake_ffprobe),
    }
    captured: dict[str, Any] = {}

    def fake_collect_checks(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        captured["settings"] = settings_arg
        captured["kwargs"] = kwargs
        return _report(optional_ok=False)

    monkeypatch.setattr(cli, "collect_checks", fake_collect_checks)
    runner = FakeRunner()

    data = status.build_environment_status(settings, runner=runner, env=env)

    assert set(data) == {"ok", "required_ok", "checked_at", "platform", "checks", "tools", "models"}
    assert data["required_ok"] is True
    assert data["ok"] is False  # optional CUDA check is reported as not ok
    assert data["platform"] == catalog.platform_key()
    datetime.fromisoformat(data["checked_at"])
    assert captured["settings"] is settings
    assert captured["kwargs"]["runner"] is runner
    assert captured["kwargs"]["env"] == env
    assert data["checks"] == _report()["checks"]

    tools = {tool["id"]: tool for tool in data["tools"]}
    assert list(tools) == ["yt-dlp", "ffmpeg"]
    for tool in tools.values():
        assert set(tool) == {
            "id",
            "label",
            "description",
            "notes",
            "current",
            "active_version",
            "previous_version",
            "installed",
            "available",
        }
        assert set(tool["current"]) == {"version", "path", "source", "ok", "message"}
        for item in tool["installed"]:
            assert set(item) == {"version", "path", "size_bytes", "installed_at"}
        for item in tool["available"]:
            assert set(item) == {"version", "label", "size_bytes", "notes"}

    ytdlp = tools["yt-dlp"]
    assert ytdlp["current"] == {
        "version": "2026.12.12",
        "path": str(fake_ytdlp),
        "source": "env",
        "ok": True,
        "message": "",
    }
    assert ytdlp["active_version"] is None
    assert ytdlp["previous_version"] is None
    assert ytdlp["installed"] == []
    assert ytdlp["available"] == [
        {
            "version": "2026.12.12",
            "label": "latest",
            "size_bytes": catalog.release_size(
                catalog.get_release("yt-dlp", "2026.12.12"), catalog.platform_key()
            ),
            "notes": catalog.get_release("yt-dlp", "2026.12.12").notes,
        }
    ]

    ffmpeg = tools["ffmpeg"]
    assert ffmpeg["current"]["version"] == "6.1.1"
    assert ffmpeg["current"]["path"] == str(fake_ffmpeg)
    assert ffmpeg["current"]["source"] == "env"
    assert ffmpeg["current"]["ok"] is True
    assert ffmpeg["available"][0]["version"] == "b6.1.1"
    assert ffmpeg["available"][0]["size_bytes"] == catalog.release_size(
        catalog.get_release("ffmpeg", "b6.1.1"), catalog.platform_key()
    )

    assert [entry["name"] for entry in data["models"]] == [
        "tiny",
        "base",
        "small",
        "medium",
        "large-v3",
        "large-v3-turbo",
        "x-asr-zh-en",
        "sensevoice-small",
        "qwen3-asr-0.6b",
    ]
    models_by_name = {entry["name"]: entry for entry in data["models"]}
    assert models_by_name["large-v3-turbo"]["kind"] == "whisper"
    assert models_by_name["x-asr-zh-en"]["kind"] == "sherpa_x_asr"
    assert models_by_name["x-asr-zh-en"]["languages"] == ["zh", "en"]
    assert {"kind", "languages", "license", "notes"} <= set(models_by_name["x-asr-zh-en"])
    assert any(call[-1] == "--version" and call[0] == str(fake_ytdlp) for call in runner.calls)
    assert any(call[-1] == "-version" and call[0] == str(fake_ffprobe) for call in runner.calls)


def test_status_ok_is_true_when_all_checks_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        cli, "collect_checks", lambda settings_arg, **kwargs: _report(optional_ok=True)
    )
    data = status.build_environment_status(
        settings,
        runner=FakeRunner(),
        env={
            "VIDTRANS_YTDLP": "/fake/yt-dlp",
            "VIDTRANS_FFMPEG": "/fake/ffmpeg",
            "VIDTRANS_FFPROBE": "/fake/ffprobe",
        },
    )
    assert data["ok"] is True
    assert data["required_ok"] is True


def test_status_reports_managed_state_and_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    managed_root = settings.data_path / "runtimes" / "yt-dlp" / "2026.12.12"
    managed_root.mkdir(parents=True)
    binary = managed_root / catalog.binary_name("yt-dlp", catalog.platform_key())
    binary.write_bytes(b"binary")
    old_root = settings.data_path / "runtimes" / "yt-dlp" / "2026.11.11"
    old_root.mkdir(parents=True)
    (old_root / catalog.binary_name("yt-dlp", catalog.platform_key())).write_bytes(b"old")
    state = RuntimeState()
    tool = state.for_tool("yt-dlp")
    tool.active = "2026.12.12"
    tool.previous = "2026.11.11"
    tool.installed["2026.12.12"] = InstalledVersion(
        "2026.12.12", "2026-12-28T00:00:00+00:00", 6
    )
    tool.installed["2026.11.11"] = InstalledVersion(
        "2026.11.11", "2026-11-11T00:00:00+00:00", 3
    )
    save_state(settings.data_path, state)
    monkeypatch.setattr(
        cli, "collect_checks", lambda settings_arg, **kwargs: _report(optional_ok=True)
    )
    monkeypatch.setattr(status, "resolve_ffmpeg", lambda *a, **k: _missing("ffmpeg"))
    monkeypatch.setattr(status, "resolve_ffprobe", lambda *a, **k: _missing("ffprobe"))

    data = status.build_environment_status(settings, runner=FakeRunner(), env={})

    tools = {tool_item["id"]: tool_item for tool_item in data["tools"]}
    ytdlp = tools["yt-dlp"]
    assert ytdlp["current"]["source"] == "managed"
    assert ytdlp["current"]["path"] == str(binary)
    assert ytdlp["current"]["ok"] is True
    assert ytdlp["active_version"] == "2026.12.12"
    assert ytdlp["previous_version"] == "2026.11.11"
    assert [item["version"] for item in ytdlp["installed"]] == ["2026.11.11", "2026.12.12"]
    assert ytdlp["installed"][1]["path"] == str(managed_root)
    assert ytdlp["installed"][1]["size_bytes"] == 6
    assert ytdlp["installed"][1]["installed_at"] == "2026-12-28T00:00:00+00:00"

    ffmpeg = tools["ffmpeg"]
    assert ffmpeg["current"]["source"] == "missing"
    assert ffmpeg["current"]["ok"] is False
    assert ffmpeg["current"]["message"]
    assert ffmpeg["available"][0]["version"] == "b6.1.1"


def test_status_ffmpeg_current_fails_when_ffprobe_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        cli, "collect_checks", lambda settings_arg, **kwargs: _report(optional_ok=True)
    )
    # Use fake binaries through env so resolution succeeds; FakeRunner fails ffprobe.
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    fake_files = {}
    for name in ("yt-dlp", "ffmpeg", "ffprobe"):
        path = fake_dir / name
        path.write_text("fake")
        fake_files[name] = str(path)
    data = status.build_environment_status(
        settings,
        runner=FakeRunner(fail_ffprobe=True),
        env={
            "VIDTRANS_YTDLP": fake_files["yt-dlp"],
            "VIDTRANS_FFMPEG": fake_files["ffmpeg"],
            "VIDTRANS_FFPROBE": fake_files["ffprobe"],
        },
    )
    ffmpeg = {tool["id"]: tool for tool in data["tools"]}["ffmpeg"]
    assert ffmpeg["current"]["ok"] is False
    assert "ffprobe" in ffmpeg["current"]["message"]


def _missing(tool: str) -> Any:
    from vidtrans.runtime.resolver import ResolvedTool

    return ResolvedTool(
        tool=tool, source="missing", path=None, command=(), ok=False, message=f"{tool} not found"
    )


def test_status_ok_ignores_non_applicable_optional_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        cli,
        "collect_checks",
        lambda settings_arg, **kwargs: _report(
            optional_ok=False, optional_applicable=False
        ),
    )
    data = status.build_environment_status(settings, runner=FakeRunner(), env={})
    assert data["required_ok"] is True
    assert data["ok"] is True

    monkeypatch.setattr(
        cli,
        "collect_checks",
        lambda settings_arg, **kwargs: _report(
            optional_ok=False, optional_applicable=True
        ),
    )
    data = status.build_environment_status(settings, runner=FakeRunner(), env={})
    assert data["required_ok"] is True
    assert data["ok"] is False


def test_status_required_failure_keeps_ok_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    report = _report(optional_ok=True)
    report["checks"][0]["ok"] = False
    report["required_failures"] = ["ffmpeg"]
    monkeypatch.setattr(cli, "collect_checks", lambda settings_arg, **kwargs: report)

    data = status.build_environment_status(settings, runner=FakeRunner(), env={})

    assert data["required_ok"] is False
    assert data["ok"] is False


def test_preflight_probes_each_tool_exactly_once(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    fake_ytdlp = fake_dir / "yt-dlp"
    fake_ffmpeg = fake_dir / "ffmpeg"
    fake_ffprobe = fake_dir / "ffprobe"
    for fake_file in (fake_ytdlp, fake_ffmpeg, fake_ffprobe):
        fake_file.write_text("fake")
    env = {
        "VIDTRANS_YTDLP": str(fake_ytdlp),
        "VIDTRANS_FFMPEG": str(fake_ffmpeg),
        "VIDTRANS_FFPROBE": str(fake_ffprobe),
    }
    runner = FakeRunner()

    data = status.build_environment_status(
        settings,
        runner=runner,
        env=env,
        font_dirs=[],
        cuda_probe=lambda: False,
    )

    calls = Counter(tuple(call) for call in runner.calls)
    assert calls == {
        (str(fake_ffmpeg), "-version"): 1,
        (str(fake_ffprobe), "-version"): 1,
        (str(fake_ffmpeg), "-hide_banner", "-filters"): 1,
        (str(fake_ffmpeg), "-hide_banner", "-encoders"): 1,
        (str(fake_ytdlp), "--version"): 1,
    }
    tools = {tool["id"]: tool for tool in data["tools"]}
    assert tools["yt-dlp"]["current"]["ok"] is True
    assert tools["yt-dlp"]["current"]["version"] == "2026.12.12"
    assert tools["ffmpeg"]["current"]["ok"] is True
    assert tools["ffmpeg"]["current"]["version"] == "6.1.1"
    datetime.fromisoformat(data["checked_at"])


def test_preflight_emits_structured_timing_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    events: list[tuple[str, dict[str, Any]]] = []
    import vidtrans.logging as logging_module

    monkeypatch.setattr(
        logging_module,
        "log_event",
        lambda event, **fields: events.append((event, fields)),
    )
    monkeypatch.setattr(
        cli,
        "collect_checks",
        lambda settings_arg, **kwargs: _report(optional_ok=True),
    )

    status.build_environment_status(settings, runner=FakeRunner(), env={})

    preflight = [fields for event, fields in events if event == "environment.preflight"]
    assert len(preflight) == 1
    fields = preflight[0]
    assert set(fields) == {"duration_ms", "probe_count", "ok", "checks"}
    assert isinstance(fields["duration_ms"], (int, float))
    assert fields["duration_ms"] >= 0
    assert isinstance(fields["probe_count"], int)
    assert fields["ok"] is True
    assert fields["checks"] == 2
    serialized = str(fields)
    assert str(tmp_path) not in serialized
    assert "/fake/" not in serialized


def test_status_surfaces_applicable_gpu_failures(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    fake_ytdlp = fake_dir / "yt-dlp"
    fake_ffmpeg = fake_dir / "ffmpeg"
    fake_ffprobe = fake_dir / "ffprobe"
    for fake_file in (fake_ytdlp, fake_ffmpeg, fake_ffprobe):
        fake_file.write_text("fake")
    font_dir = tmp_path / "fonts"
    font_dir.mkdir()
    (font_dir / "NotoSansCJK-Regular.ttc").write_bytes(b"font")
    env = {
        "VIDTRANS_YTDLP": str(fake_ytdlp),
        "VIDTRANS_FFMPEG": str(fake_ffmpeg),
        "VIDTRANS_FFPROBE": str(fake_ffprobe),
    }

    nvenc_missing = status.build_environment_status(
        settings,
        runner=FakeRunner(),
        env=env,
        font_dirs=[font_dir],
        cuda_probe=lambda: True,
    )
    checks = {item["name"]: item for item in nvenc_missing["checks"]}
    assert nvenc_missing["required_ok"] is True
    assert checks["cuda"]["ok"] is True
    assert checks["nvenc"]["ok"] is False
    assert checks["nvenc"]["applicable"] is True
    assert nvenc_missing["ok"] is False

    def failing_cuda() -> bool:
        raise RuntimeError("cuda probe failed")

    cuda_failed = status.build_environment_status(
        settings,
        runner=FakeRunner(),
        env=env,
        font_dirs=[font_dir],
        cuda_probe=failing_cuda,
    )
    cuda_checks = {item["name"]: item for item in cuda_failed["checks"]}
    assert cuda_failed["required_ok"] is True
    assert cuda_checks["cuda"]["ok"] is False
    assert cuda_checks["cuda"]["applicable"] is True
    assert cuda_checks["cuda"]["repair"]["kind"] == "manual"
    assert cuda_checks["nvenc"]["applicable"] is False
    assert cuda_failed["ok"] is False

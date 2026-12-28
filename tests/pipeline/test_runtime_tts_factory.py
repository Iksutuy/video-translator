"""Tests for TTS provider construction and has_tts with native configs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from vidtrans.config import Settings
from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.media.dub import DubResult
from vidtrans.media.probe import MediaInfo
from vidtrans.services.tts_service import TtsResult


class _TtsSettingsService:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    def get_provider(self, name: str) -> dict[str, Any]:
        if name != "tts_cloud":
            raise KeyError(name)
        return dict(self.config)


def _openai_config() -> dict[str, Any]:
    return {
        "provider_id": "openai",
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test",
        "model": "tts-1",
        "voice": "alloy",
        "default_voice": "alloy",
        "response_format": "mp3",
    }


def _bailian_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "ws-1",
        "api_key": "sk-test",
        "model": "qwen-audio-3.1-tts-flash",
        "voice": "",
        "default_voice": "longanhuan_v3.1",
        "response_format": "mp3",
    }
    config.update(overrides)
    return config


def _volcengine_config() -> dict[str, Any]:
    return {
        "provider_id": "volcengine",
        "base_url": "https://voice.cn-beijing.volces.com",
        "workspace_id": "",
        "api_key": "sk-test",
        "model": "doubao-seed-tts-3.0",
        "voice": "",
        "default_voice": "multi_female_tuanzi_v3_uranus_bigtts",
        "response_format": "mp3",
    }


@pytest.mark.parametrize(
    "config",
    [
        _openai_config(),
        _bailian_config(),
        _volcengine_config(),
    ],
)
def test_has_tts_accepts_legacy_and_native_configs(
    settings: Settings, config: dict[str, Any]
) -> None:
    import vidtrans.pipeline.runtime as runtime_module

    backend = runtime_module.RuntimeBackend(
        settings,
        _TtsSettingsService(config),  # type: ignore[arg-type]
    )
    assert backend.has_tts() is True


def test_has_tts_rejects_unresolved_workspace_and_missing_voice(settings: Settings) -> None:
    import vidtrans.pipeline.runtime as runtime_module

    missing_workspace = runtime_module.RuntimeBackend(
        settings,
        _TtsSettingsService(_bailian_config(workspace_id="")),  # type: ignore[arg-type]
    )
    assert missing_workspace.has_tts() is False

    missing_voice = runtime_module.RuntimeBackend(
        settings,
        _TtsSettingsService(_volcengine_config() | {"default_voice": "", "voice": ""}),  # type: ignore[arg-type]
    )
    assert missing_voice.has_tts() is False


def _install_dub_fakes(monkeypatch: pytest.MonkeyPatch, record: dict[str, Any]) -> Any:
    import vidtrans.pipeline.runtime as runtime_module

    class RecordingTtsService:
        def __init__(
            self,
            provider: Any,
            *,
            provider_model: str,
            cache_dir: Path,
            cache: Any = None,
            duration_probe: Any = None,
        ) -> None:
            record["provider"] = provider
            record["provider_model"] = provider_model

        def synthesize_cues(
            self,
            cues: Any,
            request: Any,
            on_progress: Any,
            is_cancelled: Any,
            video_duration_ms: int | None = None,
        ) -> TtsResult:
            record["voice"] = request.voice
            record["request"] = request
            return TtsResult()

    def fake_build_dub_track(
        clips: Any,
        video_duration_ms: int,
        mode: str,
        original_audio: Any,
        output_path: Path,
        *,
        on_progress: Any = None,
        mix_volume: float = 0.15,
        **kwargs: Any,
    ) -> DubResult:
        if on_progress is not None:
            on_progress(1.0)
        return DubResult(output_path=str(output_path), duration_ms=video_duration_ms, chunks=1)

    monkeypatch.setattr(runtime_module, "TtsService", RecordingTtsService)
    monkeypatch.setattr(runtime_module, "build_dub_track", fake_build_dub_track)
    return runtime_module


def test_synthesize_dub_uses_factory_and_provider_id_in_cache_key(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    record: dict[str, Any] = {}
    runtime_module = _install_dub_fakes(monkeypatch, record)
    built: dict[str, Any] = {}

    class FakeProvider:
        warnings: list[str] = []

    def fake_build_tts_provider(config: dict[str, Any], *, client_factory: Any = None) -> Any:
        built["config"] = config
        built["client_factory"] = client_factory
        return FakeProvider()

    monkeypatch.setattr(runtime_module, "build_tts_provider", fake_build_tts_provider)
    settings.ffmpeg_bin = "/fake/bin/ffmpeg"
    config = _volcengine_config()
    client_factory_calls: list[dict[str, Any]] = []

    def client_factory(**kwargs: Any) -> Any:
        client_factory_calls.append(kwargs)
        return SimpleNamespace()

    backend = runtime_module.RuntimeBackend(
        settings,
        _TtsSettingsService(config),  # type: ignore[arg-type]
        client_factory=client_factory,
    )
    original = tmp_path / "video.mkv"
    original.write_bytes(b"video")
    backend.probe_media = lambda path: MediaInfo(  # type: ignore[method-assign]
        width=1, height=1, duration_ms=1000, has_video=True, has_audio=False
    )

    backend.synthesize_dub(
        [Cue(1, 0, 500, "hi")],
        TaskOptions(dubbing_mode="mix"),
        1000,
        original,
        tmp_path / "dub.wav",
        lambda _: None,
        lambda: False,
    )

    assert built["config"]["provider_id"] == "volcengine"
    assert built["client_factory"] is client_factory
    assert client_factory_calls == []
    assert record["provider_model"] == (
        "https://voice.cn-beijing.volces.com|doubao-seed-tts-3.0|volcengine"
    )
    assert record["voice"] == "multi_female_tuanzi_v3_uranus_bigtts"


def test_synthesize_dub_openai_still_uses_client_factory(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    record: dict[str, Any] = {}
    runtime_module = _install_dub_fakes(monkeypatch, record)
    settings.ffmpeg_bin = "/fake/bin/ffmpeg"
    client_calls: list[dict[str, Any]] = []

    def client_factory(**kwargs: Any) -> Any:
        client_calls.append(kwargs)
        return SimpleNamespace()

    backend = runtime_module.RuntimeBackend(
        settings,
        _TtsSettingsService(_openai_config()),  # type: ignore[arg-type]
        client_factory=client_factory,
    )
    original = tmp_path / "video.mkv"
    original.write_bytes(b"video")
    backend.probe_media = lambda path: MediaInfo(  # type: ignore[method-assign]
        width=1, height=1, duration_ms=1000, has_video=True, has_audio=False
    )

    backend.synthesize_dub(
        [Cue(1, 0, 500, "hi")],
        TaskOptions(dubbing_mode="mix"),
        1000,
        original,
        tmp_path / "dub.wav",
        lambda _: None,
        lambda: False,
    )

    assert client_calls == [
        {"api_key": "sk-test", "base_url": "https://api.example.com/v1", "timeout": 120}
    ]
    assert record["provider_model"] == "https://api.example.com/v1|tts-1|openai"
    assert record["voice"] == "alloy"

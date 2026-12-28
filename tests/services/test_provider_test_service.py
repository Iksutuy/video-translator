"""Tests for capability-aware provider connectivity checks."""

from __future__ import annotations

from typing import Any

import pytest

from vidtrans.config import Settings
from vidtrans.services import provider_test_service as provider_test_module
from vidtrans.services.provider_test_service import test_provider as run_provider_test


class _FakeModels:
    def __init__(self, record: list[str]) -> None:
        self._record = record

    def list(self) -> list[Any]:
        self._record.append("models.list")
        return []


class _FakeClient:
    def __init__(self, record: list[str]) -> None:
        self.models = _FakeModels(record)


class _FakeService:
    def __init__(self, providers: dict[str, dict[str, Any]], secrets: list[str]) -> None:
        self._providers = providers
        self._secrets = list(secrets)

    def get_provider(self, name: str) -> dict[str, Any]:
        if name not in self._providers:
            raise KeyError(name)
        return dict(self._providers[name])

    def secret_values(self) -> list[str]:
        return list(self._secrets)


class _FakeTtsProvider:
    def __init__(self, audio: bytes = b"mp3-bytes", error: Exception | None = None) -> None:
        self.audio = audio
        self.error = error
        self.calls: list[tuple[str, str, float, str | None]] = []
        self.closed = False

    def synthesize(self, text: str, voice: str, speed: float, language: str | None) -> bytes:
        self.calls.append((text, voice, speed, language))
        if self.error is not None:
            raise self.error
        return self.audio

    def close(self) -> None:
        self.closed = True


def _openai_config(provider: str) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-secret",
        "model": "test-model",
    }
    if provider == "tts_cloud":
        config["voice"] = "alloy"
    return config


@pytest.mark.parametrize("provider", ["llm", "asr_cloud", "tts_cloud"])
def test_openai_compatible_providers_use_models_list(settings: Settings, provider: str) -> None:
    record: list[str] = []
    received: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> _FakeClient:
        received.append(kwargs)
        return _FakeClient(record)

    service = _FakeService({provider: _openai_config(provider)}, secrets=["sk-secret"])
    result = run_provider_test(settings, service, provider, client_factory=factory)  # type: ignore[arg-type]

    assert result == {"ok": True, "message": "连接成功"}
    assert record == ["models.list"]
    assert received == [
        {"api_key": "sk-secret", "base_url": "https://api.openai.com/v1", "timeout": 15}
    ]


def test_llm_preset_still_uses_models_list(settings: Settings) -> None:
    record: list[str] = []
    config = {
        "provider_id": "deepseek",
        "base_url": "https://api.deepseek.com",
        "api_key": "sk-secret",
        "model": "deepseek-flash",
    }
    service = _FakeService({"llm": config}, secrets=["sk-secret"])

    def factory(**kwargs: Any) -> _FakeClient:
        return _FakeClient(record)

    result = run_provider_test(
        settings,
        service,
        "llm",
        client_factory=factory,  # type: ignore[arg-type]
    )
    assert result == {"ok": True, "message": "连接成功"}
    assert record == ["models.list"]


def test_openai_compatible_missing_fields_fails(settings: Settings) -> None:
    config = {"provider_id": "openai", "base_url": "", "api_key": "sk", "model": "m"}
    service = _FakeService({"asr_cloud": config}, secrets=[])
    result = run_provider_test(settings, service, "asr_cloud")  # type: ignore[arg-type]
    assert result["ok"] is False
    assert "未填写完整" in result["message"]


def test_native_asr_validates_configuration_without_network(settings: Settings) -> None:
    config = {
        "provider_id": "bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "ws-1",
        "api_key": "sk-secret",
        "model": "qwen-audio-3.1-asr-flash",
    }
    service = _FakeService({"asr_cloud": config}, secrets=["sk-secret"])

    def fail_factory(**kwargs: Any) -> Any:
        raise AssertionError("native ASR must not build an OpenAI client")

    result = run_provider_test(
        settings,
        service,
        "asr_cloud",
        client_factory=fail_factory,  # type: ignore[arg-type]
    )
    assert result["ok"] is True
    assert "配置完整" in result["message"]
    assert "未实际调用" in result["message"]
    assert "sk-secret" not in result["message"]


def test_native_asr_missing_workspace_fails_clearly(settings: Settings) -> None:
    config = {
        "provider_id": "bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "",
        "api_key": "sk-secret",
        "model": "qwen-audio-3.1-asr-flash",
    }
    service = _FakeService({"asr_cloud": config}, secrets=["sk-secret"])
    result = run_provider_test(settings, service, "asr_cloud")  # type: ignore[arg-type]
    assert result["ok"] is False
    assert "业务空间" in result["message"]
    assert "sk-secret" not in result["message"]


def test_native_asr_volcengine_validates_configuration(settings: Settings) -> None:
    config = {
        "provider_id": "volcengine",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "workspace_id": "",
        "api_key": "sk-secret",
        "model": "doubao-seed-2-1-lite-260915",
    }
    service = _FakeService({"asr_cloud": config}, secrets=["sk-secret"])
    result = run_provider_test(settings, service, "asr_cloud")  # type: ignore[arg-type]
    assert result["ok"] is True
    assert "配置完整" in result["message"]


def _native_tts_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "ws-1",
        "api_key": "sk-secret",
        "model": "qwen-audio-3.1-tts-flash",
        "voice": "",
        "default_voice": "longanhuan_v3.1",
    }
    config.update(overrides)
    return config


def test_native_tts_synthesizes_short_test_text(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_provider = _FakeTtsProvider()
    captured: dict[str, Any] = {}

    def fake_build(config: dict[str, Any], *, client_factory: Any = None) -> _FakeTtsProvider:
        captured["config"] = config
        captured["client_factory"] = client_factory
        return fake_provider

    monkeypatch.setattr(provider_test_module, "build_tts_provider", fake_build)
    service = _FakeService({"tts_cloud": _native_tts_config()}, secrets=["sk-secret"])
    result = run_provider_test(settings, service, "tts_cloud")  # type: ignore[arg-type]

    assert result["ok"] is True
    assert "合成成功" in result["message"]
    assert fake_provider.calls == [("测试", "longanhuan_v3.1", 1.0, None)]
    assert fake_provider.closed is True
    assert captured["config"]["provider_id"] == "bailian"
    assert "sk-secret" not in repr(result)


def test_native_tts_empty_audio_fails(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_provider = _FakeTtsProvider(audio=b"")
    monkeypatch.setattr(
        provider_test_module,
        "build_tts_provider",
        lambda config, *, client_factory=None: fake_provider,
    )
    service = _FakeService({"tts_cloud": _native_tts_config()}, secrets=["sk-secret"])
    result = run_provider_test(settings, service, "tts_cloud")  # type: ignore[arg-type]
    assert result["ok"] is False
    assert "空音频" in result["message"]


def test_native_tts_missing_voice_fails_before_building(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_build(config: dict[str, Any], *, client_factory: Any = None) -> Any:
        raise AssertionError("must not build a provider without a voice")

    monkeypatch.setattr(provider_test_module, "build_tts_provider", fail_build)
    service = _FakeService(
        {"tts_cloud": _native_tts_config(voice="", default_voice="")}, secrets=["sk-secret"]
    )
    result = run_provider_test(settings, service, "tts_cloud")  # type: ignore[arg-type]
    assert result["ok"] is False
    assert "音色" in result["message"]


def test_native_tts_missing_workspace_fails_before_building(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_build(config: dict[str, Any], *, client_factory: Any = None) -> Any:
        raise AssertionError("must not build a provider without a workspace")

    monkeypatch.setattr(provider_test_module, "build_tts_provider", fail_build)
    service = _FakeService(
        {"tts_cloud": _native_tts_config(workspace_id="")}, secrets=["sk-secret"]
    )
    result = run_provider_test(settings, service, "tts_cloud")  # type: ignore[arg-type]
    assert result["ok"] is False
    assert "业务空间" in result["message"]


def test_native_tts_failure_redacts_secret(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_provider = _FakeTtsProvider(error=RuntimeError("boom sk-secret"))
    monkeypatch.setattr(
        provider_test_module,
        "build_tts_provider",
        lambda config, *, client_factory=None: fake_provider,
    )
    service = _FakeService({"tts_cloud": _native_tts_config()}, secrets=["sk-secret"])
    result = run_provider_test(settings, service, "tts_cloud")  # type: ignore[arg-type]
    assert result["ok"] is False
    assert "sk-secret" not in result["message"]
    assert "连接失败" in result["message"]
    assert fake_provider.closed is True

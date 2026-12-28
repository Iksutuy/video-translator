"""Tests for TTS provider construction and protocol routing."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from vidtrans.domain.errors import ConfigError
from vidtrans.providers.tts.bailian import BailianTtsProvider
from vidtrans.providers.tts.factory import build_tts_provider, validate_tts_config
from vidtrans.providers.tts.openai_compat import OpenAiCompatibleTtsProvider
from vidtrans.providers.tts.volcengine import VolcengineTtsProvider

VOICE = "multi_female_tuanzi_v3_uranus_bigtts"


def openai_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "openai",
        "api_key": "sk-openai",
        "base_url": "https://api.openai.com/v1",
        "model": "tts-1",
        "response_format": "mp3",
        "voice": "alloy",
    }
    config.update(overrides)
    return config


def bailian_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "bailian",
        "api_key": "sk-bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "ws-abc",
        "model": "qwen-audio-3.1-tts-flash",
        "response_format": "mp3",
        "voice": "longanhuan_v3.1",
        "default_voice": "longanhuan_v3.1",
    }
    config.update(overrides)
    return config


def volcengine_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "volcengine",
        "api_key": "sk-volc",
        "base_url": "https://voice.cn-beijing.volces.com",
        "model": "doubao-seed-tts-3.0",
        "response_format": "mp3",
        "voice": VOICE,
        "default_voice": VOICE,
    }
    config.update(overrides)
    return config


def exploding_client_factory(**kwargs: Any) -> Any:
    raise AssertionError("native protocols must not use the OpenAI client factory")


def test_openai_protocol_uses_client_factory_with_timeout() -> None:
    calls: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace()

    provider = build_tts_provider(openai_config(), client_factory=factory)
    assert isinstance(provider, OpenAiCompatibleTtsProvider)
    assert provider.model == "tts-1"
    assert provider.response_format == "mp3"
    assert calls == [
        {"api_key": "sk-openai", "base_url": "https://api.openai.com/v1", "timeout": 120}
    ]

    legacy = {"api_key": "sk-legacy", "base_url": "https://api.example.com/v1", "model": "tts-1"}
    legacy_provider = build_tts_provider(legacy, client_factory=lambda **kwargs: SimpleNamespace())
    assert isinstance(legacy_provider, OpenAiCompatibleTtsProvider)


def test_unknown_provider_id_falls_back_to_openai() -> None:
    provider = build_tts_provider(
        openai_config(provider_id="custom"),
        client_factory=lambda **kwargs: SimpleNamespace(),
    )
    assert isinstance(provider, OpenAiCompatibleTtsProvider)


def test_bailian_protocol_resolves_workspace_and_ignores_client_factory() -> None:
    provider = build_tts_provider(bailian_config(), client_factory=exploding_client_factory)
    assert isinstance(provider, BailianTtsProvider)
    assert provider.base_url == "https://ws-abc.cn-beijing.maas.aliyuncs.com"
    assert provider.url == (
        "https://ws-abc.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"
    )
    assert provider.model == "qwen-audio-3.1-tts-flash"
    provider.close()


def test_bailian_protocol_requires_workspace_id() -> None:
    with pytest.raises(ConfigError) as excinfo:
        build_tts_provider(bailian_config(workspace_id=""), client_factory=exploding_client_factory)
    message = excinfo.value.message
    assert "业务空间" in message
    assert "workspace_id" in message


def test_volcengine_protocol_builds_streaming_url() -> None:
    provider = build_tts_provider(volcengine_config(), client_factory=exploding_client_factory)
    assert isinstance(provider, VolcengineTtsProvider)
    assert provider.url_for(VOICE) == (
        f"https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{VOICE}/streaming"
    )
    assert provider.model == "doubao-seed-tts-3.0"
    provider.close()


@pytest.mark.parametrize(
    ("provider_id", "base_url", "model"),
    [
        ("openai", "https://api.openai.com/v1", "tts-1"),
        (
            "bailian",
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "qwen-audio-3.1-tts-flash",
        ),
        ("volcengine", "https://voice.cn-beijing.volces.com", "doubao-seed-tts-3.0"),
    ],
)
@pytest.mark.parametrize("missing", ["api_key", "base_url", "model"])
def test_missing_required_field_raises_config_error(
    provider_id: str, base_url: str, model: str, missing: str
) -> None:
    config: dict[str, Any] = {
        "provider_id": provider_id,
        "api_key": "sk",
        "base_url": base_url,
        "workspace_id": "ws-1",
        "model": model,
    }
    config[missing] = ""
    with pytest.raises(ConfigError) as excinfo:
        build_tts_provider(config, client_factory=lambda **kwargs: SimpleNamespace())
    assert missing in excinfo.value.message or missing in (excinfo.value.detail or "")


def test_invalid_base_url_scheme_raises_config_error() -> None:
    with pytest.raises(ConfigError) as excinfo:
        build_tts_provider(
            openai_config(base_url="api.openai.com/v1"),
            client_factory=lambda **kwargs: SimpleNamespace(),
        )
    assert "http" in excinfo.value.message


def test_validate_tts_config_reports_bailian_workspace_problem() -> None:
    validate_tts_config(openai_config())
    validate_tts_config(volcengine_config())
    with pytest.raises(ConfigError):
        validate_tts_config(bailian_config(workspace_id=""))

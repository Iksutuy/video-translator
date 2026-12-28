"""Tests for ASR provider construction and protocol routing."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from vidtrans.domain.errors import ConfigError
from vidtrans.providers.asr.bailian import BailianAsrProvider
from vidtrans.providers.asr.factory import build_asr_provider, validate_asr_config
from vidtrans.providers.asr.openai_compat import OpenAiCompatibleAsrProvider
from vidtrans.providers.asr.volcengine import VolcengineAsrProvider


def openai_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "openai",
        "api_key": "sk-openai",
        "base_url": "https://api.openai.com/v1",
        "model": "whisper-1",
    }
    config.update(overrides)
    return config


def bailian_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "bailian",
        "api_key": "sk-bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "ws-abc",
        "model": "qwen-audio-3.1-asr-flash",
    }
    config.update(overrides)
    return config


def volcengine_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "volcengine",
        "api_key": "sk-volc",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seed-2-1-lite-260915",
    }
    config.update(overrides)
    return config


def exploding_client_factory(**kwargs: Any) -> Any:
    raise AssertionError("native protocols must not use the OpenAI client factory")


def test_openai_protocol_uses_client_factory_and_legacy_config() -> None:
    calls: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace()

    provider = build_asr_provider(openai_config(), client_factory=factory)
    assert isinstance(provider, OpenAiCompatibleAsrProvider)
    assert provider.model == "whisper-1"
    assert calls == [{"api_key": "sk-openai", "base_url": "https://api.openai.com/v1"}]

    legacy = {"api_key": "sk-legacy", "base_url": "https://api.example.com/v1", "model": "m"}
    legacy_provider = build_asr_provider(legacy, client_factory=lambda **kwargs: SimpleNamespace())
    assert isinstance(legacy_provider, OpenAiCompatibleAsrProvider)
    assert legacy_provider.model == "m"


def test_unknown_provider_id_falls_back_to_openai() -> None:
    provider = build_asr_provider(
        openai_config(provider_id="custom-openai"),
        client_factory=lambda **kwargs: SimpleNamespace(),
    )
    assert isinstance(provider, OpenAiCompatibleAsrProvider)


def test_bailian_protocol_resolves_workspace_placeholder() -> None:
    provider = build_asr_provider(
        bailian_config(), client_factory=exploding_client_factory, ffmpeg_path="/bin/ffmpeg"
    )
    assert isinstance(provider, BailianAsrProvider)
    assert provider.base_url == "https://ws-abc.cn-beijing.maas.aliyuncs.com"
    assert provider.url == (
        "https://ws-abc.cn-beijing.maas.aliyuncs.com"
        "/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert provider.ffmpeg_path == "/bin/ffmpeg"
    provider.close()


def test_bailian_protocol_accepts_underscore_placeholder() -> None:
    provider = build_asr_provider(
        bailian_config(
            base_url="https://{workspace_id}.cn-beijing.maas.aliyuncs.com",
            workspace_id="ws-under",
        ),
        client_factory=exploding_client_factory,
    )
    assert isinstance(provider, BailianAsrProvider)
    assert provider.base_url == "https://ws-under.cn-beijing.maas.aliyuncs.com"
    provider.close()


def test_bailian_protocol_requires_workspace_id() -> None:
    with pytest.raises(ConfigError) as excinfo:
        build_asr_provider(bailian_config(workspace_id=""), client_factory=exploding_client_factory)
    message = excinfo.value.message
    assert "业务空间" in message
    assert "workspace_id" in message


def test_volcengine_protocol_builds_responses_url() -> None:
    provider = build_asr_provider(
        volcengine_config(), client_factory=exploding_client_factory, ffmpeg_path="/bin/ffmpeg"
    )
    assert isinstance(provider, VolcengineAsrProvider)
    assert provider.url == "https://ark.cn-beijing.volces.com/api/v3/responses"
    assert provider.model == "doubao-seed-2-1-lite-260915"
    provider.close()


def test_volcengine_protocol_without_api_v3_suffix() -> None:
    provider = build_asr_provider(
        volcengine_config(base_url="https://ark.cn-beijing.volces.com"),
        client_factory=exploding_client_factory,
    )
    assert isinstance(provider, VolcengineAsrProvider)
    assert provider.url == "https://ark.cn-beijing.volces.com/api/v3/responses"
    provider.close()


@pytest.mark.parametrize(
    ("provider_id", "base_url", "model"),
    [
        ("openai", "https://api.openai.com/v1", "whisper-1"),
        (
            "bailian",
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "qwen-audio-3.1-asr-flash",
        ),
        ("volcengine", "https://ark.cn-beijing.volces.com/api/v3", "doubao-seed-2-1-lite-260915"),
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
        build_asr_provider(config, client_factory=lambda **kwargs: SimpleNamespace())
    assert missing in excinfo.value.message or missing in (excinfo.value.detail or "")


def test_invalid_base_url_scheme_raises_config_error() -> None:
    with pytest.raises(ConfigError) as excinfo:
        build_asr_provider(
            openai_config(base_url="api.openai.com/v1"),
            client_factory=lambda **kwargs: SimpleNamespace(),
        )
    assert "http" in excinfo.value.message


def test_validate_asr_config_reports_bailian_workspace_problem() -> None:
    validate_asr_config(openai_config())
    with pytest.raises(ConfigError):
        validate_asr_config(bailian_config(workspace_id=""))


def test_preset_protocol_overrides_provider_id_routing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_presets = types.ModuleType("vidtrans.providers.presets")

    def get_preset(capability: str, provider_id: str) -> dict[str, str] | None:
        if capability == "asr_cloud" and provider_id == "my-volc":
            return {"protocol": "volcengine_ark"}
        return None

    fake_presets.get_preset = get_preset  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "vidtrans.providers.presets", fake_presets)

    provider = build_asr_provider(
        {
            "provider_id": "my-volc",
            "api_key": "sk",
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "model": "doubao-seed-2-1-lite-260915",
        },
        client_factory=exploding_client_factory,
    )
    assert isinstance(provider, VolcengineAsrProvider)
    provider.close()


def test_ffmpeg_path_is_forwarded_to_native_provider(tmp_path: Path) -> None:
    provider = build_asr_provider(
        bailian_config(), client_factory=exploding_client_factory, ffmpeg_path=None
    )
    assert isinstance(provider, BailianAsrProvider)
    assert provider.ffmpeg_path is None
    provider.close()

"""Tests for cloud ASR provider construction through the provider factory."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from vidtrans.config import Settings
from vidtrans.domain.errors import AsrUnavailableError
from vidtrans.providers.asr.bailian import BailianAsrProvider
from vidtrans.providers.asr.openai_compat import OpenAiCompatibleAsrProvider
from vidtrans.providers.asr.volcengine import VolcengineAsrProvider
from vidtrans.services.asr_service import AsrService


class _FakeSettingsService:
    def __init__(self, asr_cloud: dict[str, Any]) -> None:
        self._asr_cloud = asr_cloud
        self._local = {"device": "auto", "model": "small", "compute_type": "auto"}

    def get_provider(self, name: str) -> dict[str, Any]:
        if name == "asr_cloud":
            return dict(self._asr_cloud)
        if name == "local_asr":
            return dict(self._local)
        raise KeyError(name)


def _bailian_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "provider_id": "bailian",
        "api_key": "sk-bailian",
        "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        "workspace_id": "ws-abc",
        "model": "qwen-audio-3.1-asr-flash",
    }
    config.update(overrides)
    return config


def test_cloud_branch_uses_client_factory_for_openai(settings: Settings) -> None:
    calls: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace()

    service = AsrService(
        settings,
        _FakeSettingsService(  # type: ignore[arg-type]
            {
                "provider_id": "openai",
                "api_key": "sk-openai",
                "base_url": "https://api.openai.com/v1",
                "model": "whisper-1",
            }
        ),
        client_factory=factory,
    )
    provider = service.build_provider("cloud")
    assert isinstance(provider, OpenAiCompatibleAsrProvider)
    assert provider.model == "whisper-1"
    assert calls == [{"api_key": "sk-openai", "base_url": "https://api.openai.com/v1"}]


def test_cloud_branch_bailian_ignores_client_factory_and_applies_model_override(
    settings: Settings,
) -> None:
    def fail_factory(**kwargs: Any) -> Any:
        raise AssertionError("native ASR must not create an OpenAI client")

    service = AsrService(
        settings,
        _FakeSettingsService(_bailian_config()),  # type: ignore[arg-type]
        client_factory=fail_factory,
    )
    provider = service.build_provider("cloud", model_override="qwen-audio-custom")
    try:
        assert isinstance(provider, BailianAsrProvider)
        assert provider.model == "qwen-audio-custom"
        assert provider.base_url == "https://ws-abc.cn-beijing.maas.aliyuncs.com"
        assert provider.ffmpeg_path == settings.ffmpeg_path
    finally:
        provider.close()  # type: ignore[attr-defined]


def test_cloud_branch_volcengine_routes_to_ark_provider(settings: Settings) -> None:
    service = AsrService(
        settings,
        _FakeSettingsService(  # type: ignore[arg-type]
            {
                "provider_id": "volcengine",
                "api_key": "sk-volc",
                "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                "model": "doubao-seed-2-1-lite-260915",
            }
        ),
    )
    provider = service.build_provider("cloud")
    try:
        assert isinstance(provider, VolcengineAsrProvider)
        assert provider.url == "https://ark.cn-beijing.volces.com/api/v3/responses"
    finally:
        provider.close()  # type: ignore[attr-defined]


def test_provider_factory_hook_still_wins(settings: Settings) -> None:
    sentinel = object()
    called: list[str] = []

    def provider_factory(mode: str) -> Any:
        called.append(mode)
        return sentinel

    service = AsrService(
        settings,
        _FakeSettingsService({}),  # type: ignore[arg-type]
        provider_factory=provider_factory,  # type: ignore[arg-type]
    )
    assert service.build_provider("cloud") is sentinel
    assert called == ["cloud"]


def test_cloud_configured_requires_resolvable_workspace(settings: Settings) -> None:
    missing = AsrService(
        settings,
        _FakeSettingsService(_bailian_config(workspace_id="")),  # type: ignore[arg-type]
    )
    assert missing.cloud_configured() is False
    with pytest.raises(AsrUnavailableError):
        missing.resolve_mode("cloud")
    with pytest.raises(AsrUnavailableError) as excinfo:
        missing.build_provider("cloud")
    assert "业务空间" in excinfo.value.message

    configured = AsrService(
        settings,
        _FakeSettingsService(_bailian_config()),  # type: ignore[arg-type]
    )
    assert configured.cloud_configured() is True
    assert configured.resolve_mode("cloud") == "cloud"


def test_openai_configured_behavior_unchanged(settings: Settings) -> None:
    service = AsrService(
        settings,
        _FakeSettingsService(  # type: ignore[arg-type]
            {"api_key": "", "model": "", "base_url": ""}
        ),
    )
    assert service.cloud_configured() is False

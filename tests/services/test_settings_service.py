"""Settings schema, legacy merge and secret-preservation tests."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session, sessionmaker

from vidtrans.domain.errors import ValidationError
from vidtrans.infra.repository import SettingsRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.services.settings_service import SECRET_MASK, SettingsService


@pytest.fixture()
def repository(settings, session_factory: sessionmaker[Session]) -> SettingsRepository:
    return SettingsRepository(session_factory, SecretStore.from_settings(settings))


@pytest.fixture()
def service(repository: SettingsRepository, settings) -> SettingsService:
    return SettingsService(repository, settings)


def test_provider_defaults_include_preset_fields(service: SettingsService) -> None:
    llm = service.get_provider("llm")
    assert llm["provider_id"] == "openai"
    assert "workspace_id" not in llm
    assert llm["base_url"] == "https://api.openai.com/v1"
    assert llm["model"] == ""
    assert llm["json_mode"] is True
    assert llm["timeout_s"] == 120

    asr = service.get_provider("asr_cloud")
    assert asr["provider_id"] == "openai"
    assert asr["workspace_id"] == ""
    assert asr["base_url"] == "https://api.openai.com/v1"
    assert asr["model"] == "whisper-1"

    tts = service.get_provider("tts_cloud")
    assert tts["provider_id"] == "openai"
    assert tts["workspace_id"] == ""
    assert tts["base_url"] == "https://api.openai.com/v1"
    assert tts["model"] == "tts-1"
    assert tts["default_voice"] == "alloy"
    assert tts["response_format"] == "mp3"
    assert tts["voice_catalog"] == []


def test_legacy_stored_settings_merge_new_defaults(
    service: SettingsService,
    repository: SettingsRepository,
) -> None:
    repository.set_json(
        "provider:llm",
        {"api_key": "sk-legacy", "model": "gpt-4o-mini", "base_url": "https://api.openai.com/v1"},
        secret=True,
    )
    repository.set_json(
        "provider:asr_cloud",
        {"api_key": "sk-legacy-asr", "model": "whisper-1"},
        secret=True,
    )
    repository.set_json(
        "provider:tts_cloud",
        {"api_key": "sk-legacy-tts", "model": "tts-1"},
        secret=True,
    )

    llm = service.get_provider("llm")
    assert llm["provider_id"] == "openai"
    assert llm["api_key"] == "sk-legacy"
    assert llm["model"] == "gpt-4o-mini"
    assert llm["json_mode"] is True

    asr = service.get_provider("asr_cloud")
    assert asr["provider_id"] == "openai"
    assert asr["workspace_id"] == ""
    assert asr["api_key"] == "sk-legacy-asr"

    tts = service.get_provider("tts_cloud")
    assert tts["provider_id"] == "openai"
    assert tts["workspace_id"] == ""
    assert tts["api_key"] == "sk-legacy-tts"
    assert tts["default_voice"] == "alloy"


def test_set_provider_persists_new_fields_and_masks_secret(service: SettingsService) -> None:
    public = service.set_provider(
        "asr_cloud",
        {
            "provider_id": "bailian",
            "workspace_id": "ws-123",
            "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "api_key": "sk-asr-secret",
            "model": "qwen-audio-3.1-asr-flash",
        },
    )
    assert public["api_key"] == SECRET_MASK
    assert public["provider_id"] == "bailian"
    assert public["workspace_id"] == "ws-123"

    stored = service.get_provider("asr_cloud")
    assert stored["api_key"] == "sk-asr-secret"
    assert stored["provider_id"] == "bailian"
    assert stored["workspace_id"] == "ws-123"

    # A masked or blank secret keeps the stored value while non-secret fields change.
    service.set_provider(
        "asr_cloud",
        {
            "provider_id": "volcengine",
            "workspace_id": "",
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "api_key": SECRET_MASK,
            "model": "doubao-seed-2-1-lite-260915",
        },
    )
    updated = service.get_provider("asr_cloud")
    assert updated["api_key"] == "sk-asr-secret"
    assert updated["provider_id"] == "volcengine"
    assert updated["workspace_id"] == ""

    service.set_provider("asr_cloud", {"api_key": ""})
    assert service.get_provider("asr_cloud")["api_key"] == "sk-asr-secret"
    assert service.public_provider("asr_cloud")["api_key"] == SECRET_MASK


def test_set_provider_rejects_unknown_provider_id(service: SettingsService) -> None:
    with pytest.raises(ValidationError):
        service.set_provider("llm", {"provider_id": "not-a-preset"})
    assert service.get_provider("llm")["provider_id"] == "openai"

    with pytest.raises(ValidationError):
        service.set_provider("tts_cloud", {"provider_id": "deepseek"})
    assert service.get_provider("tts_cloud")["provider_id"] == "openai"


def test_set_provider_normalizes_blank_provider_id_and_keeps_legacy_payloads(
    service: SettingsService,
) -> None:
    service.set_provider("llm", {"api_key": "sk-legacy-update", "model": "gpt-4o-mini"})
    llm = service.get_provider("llm")
    assert llm["provider_id"] == "openai"
    assert llm["api_key"] == "sk-legacy-update"

    service.set_provider("tts_cloud", {"provider_id": "", "model": "tts-1"})
    assert service.get_provider("tts_cloud")["provider_id"] == "openai"

    # Providers without preset registry entries are unaffected.
    service.set_provider("local_asr", {"device": "cpu"})
    assert service.get_provider("local_asr")["device"] == "cpu"
    assert service.public_settings()["providers"]["llm"]["api_key"] == SECRET_MASK


def test_local_asr_default_includes_cpu_threads(service: SettingsService) -> None:
    assert service.get_provider("local_asr") == {
        "device": "auto",
        "model": "small",
        "compute_type": "auto",
        "cpu_threads": 0,
    }


def test_legacy_local_asr_settings_gain_cpu_threads_default(
    service: SettingsService,
    repository: SettingsRepository,
) -> None:
    repository.set_json("provider:local_asr", {"device": "cpu", "model": "medium"})
    config = service.get_provider("local_asr")
    assert config == {
        "device": "cpu",
        "model": "medium",
        "compute_type": "auto",
        "cpu_threads": 0,
    }

    service.set_provider("local_asr", {"device": "cpu", "cpu_threads": 4})
    stored = service.get_provider("local_asr")
    assert stored["cpu_threads"] == 4
    assert stored["compute_type"] == "auto"

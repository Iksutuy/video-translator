"""Model catalog resolution: remote fetch, preset fallback and secret redaction."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

import vidtrans.logging as logging_module
import vidtrans.services.model_catalog_service as catalog_module
from vidtrans.domain.errors import ValidationError
from vidtrans.infra.repository import SettingsRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.providers.presets import get_preset
from vidtrans.services.model_catalog_service import fetch_catalog
from vidtrans.services.settings_service import SettingsService

SECRET_MASK = "••••"


@pytest.fixture()
def repository(settings, session_factory: sessionmaker[Session]) -> SettingsRepository:
    return SettingsRepository(session_factory, SecretStore.from_settings(settings))


@pytest.fixture()
def service(repository: SettingsRepository, settings) -> SettingsService:
    return SettingsService(repository, settings)


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _model_ids(payload: dict[str, Any]) -> list[str]:
    return [model["id"] for model in payload["models"]]


def _store_bailian_llm(service: SettingsService) -> None:
    service.set_provider(
        "llm",
        {
            "provider_id": "bailian",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "api_key": "sk-bailian-secret",
            "model": "qwen3.7-plus",
        },
    )


def test_llm_remote_success_parses_dedupes_and_uses_stored_key(service: SettingsService) -> None:
    _store_bailian_llm(service)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "qwen3.7-plus"},
                    {"id": "qwen3.8-flash", "label": "Qwen3.8 Flash"},
                    {"id": "qwen3.7-plus"},
                    {"id": "qwen4-max"},
                    {"id": ""},
                    {"id": "qwen3.8-flash"},
                ]
            },
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="bailian",
            api_key=SECRET_MASK,
            client=client,
        )

    assert result == {
        "models": [
            {"id": "qwen3.7-plus", "label": "qwen3.7-plus"},
            {"id": "qwen3.8-flash", "label": "Qwen3.8 Flash"},
            {"id": "qwen4-max", "label": "qwen4-max"},
        ],
        "voices": [],
        "source": "remote",
    }
    assert len(seen) == 1
    assert str(seen[0].url) == "https://dashscope.aliyuncs.com/compatible-mode/v1/models"
    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"
    assert "sk-bailian-secret" not in json.dumps(result)


def test_remote_accepts_models_key_and_string_entries(service: SettingsService) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"models": [{"id": "m1", "label": "Model 1"}, "m2", {"model": "m3"}]},
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="openai",
            base_url="https://proxy.example.com/v1/",
            api_key="sk-request-secret",
            client=client,
        )

    assert result["source"] == "remote"
    assert result["models"] == [
        {"id": "m1", "label": "Model 1"},
        {"id": "m2", "label": "m2"},
        {"id": "m3", "label": "m3"},
    ]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"data": []}),
        httpx.Response(200, text="<html>not json</html>", headers={"content-type": "text/html"}),
        httpx.Response(500, json={"error": "backend exploded"}),
    ],
)
def test_remote_failures_fall_back_to_preset(
    service: SettingsService,
    response: httpx.Response,
) -> None:
    _store_bailian_llm(service)

    def handler(request: httpx.Request) -> httpx.Response:
        return response

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="bailian",
            client=client,
        )

    preset = get_preset("llm", "bailian")
    assert preset is not None
    assert result["source"] == "preset"
    assert result["models"] == preset["models"]
    assert result["voices"] == []
    assert result.get("warning")
    assert "sk-bailian-secret" not in json.dumps(result)


def test_remote_exception_warning_redacts_secrets_and_url_credentials(
    service: SettingsService,
) -> None:
    _store_bailian_llm(service)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "failed for sk-bailian-secret via https://alice:pw@dashscope.aliyuncs.com/v1"
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "preset"
    serialized = json.dumps(result)
    assert "sk-bailian-secret" not in serialized
    assert "alice:pw" not in serialized
    assert "sk-bailian-secret" not in result.get("warning", "")


def test_remote_exception_redacts_request_api_key(service: SettingsService) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("rejected sk-request-secret")

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="deepseek",
            base_url="https://api.deepseek.com",
            api_key="sk-request-secret",
            client=client,
        )

    assert result["source"] == "preset"
    assert "sk-request-secret" not in json.dumps(result)


def test_masked_key_is_not_sent_when_provider_and_base_url_both_differ(
    service: SettingsService,
) -> None:
    service.set_provider(
        "llm",
        {
            "provider_id": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-openai-secret",
            "model": "gpt-4o-mini",
        },
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "deepseek-flash"}]})

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="deepseek",
            base_url="https://api.deepseek.com",
            api_key=SECRET_MASK,
            client=client,
        )

    assert result["source"] == "remote"
    assert "authorization" not in seen[0].headers
    assert "sk-openai-secret" not in json.dumps(result)
    assert service.get_provider("llm")["api_key"] == "sk-openai-secret"


def test_masked_key_uses_stored_key_for_same_origin(service: SettingsService) -> None:
    service.set_provider(
        "llm",
        {
            "provider_id": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-deepseek-secret",
            "model": "deepseek-flash",
        },
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "deepseek-flash"}]})

    with _client(handler) as client:
        fetch_catalog(
            service,
            capability="llm",
            provider_id="deepseek",
            base_url="https://api.deepseek.com/v1",
            api_key=SECRET_MASK,
            client=client,
        )

    assert seen[0].headers["authorization"] == "Bearer sk-deepseek-secret"


def test_masked_key_uses_stored_key_for_same_origin_when_provider_differs(service: SettingsService) -> None:
    _store_bailian_llm(service)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "qwen3.7-plus"}]})

    with _client(handler) as client:
        fetch_catalog(
            service,
            capability="llm",
            provider_id="openai",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/",
            api_key="",
            client=client,
        )

    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"


def test_masked_key_is_not_reused_when_base_url_host_differs(service: SettingsService) -> None:
    service.set_provider(
        "llm",
        {
            "provider_id": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-deepseek-secret",
            "model": "deepseek-flash",
        },
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "deepseek-flash"}]})

    with _client(handler) as client:
        fetch_catalog(
            service,
            capability="llm",
            provider_id="deepseek",
            base_url="https://attacker.example/v1",
            api_key=SECRET_MASK,
            client=client,
        )

    assert "authorization" not in seen[0].headers


def test_explicit_request_key_is_used_but_not_persisted_or_echoed(
    service: SettingsService,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "deepseek-v4-pro"}]})

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="deepseek",
            base_url="https://api.deepseek.com",
            api_key="sk-ephemeral-secret",
            client=client,
        )

    assert result["source"] == "remote"
    assert seen[0].headers["authorization"] == "Bearer sk-ephemeral-secret"
    assert "sk-ephemeral-secret" not in json.dumps(result)
    assert service.get_provider("llm")["api_key"] == ""


def test_remote_client_is_created_with_timeout_and_closed(service: SettingsService) -> None:
    _store_bailian_llm(service)
    real_client = httpx.Client
    captured: dict[str, Any] = {}
    closed: list[bool] = []

    class _FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)
            self._inner = real_client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, json={"data": [{"id": "qwen3.7-plus"}]})
                )
            )

        def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
            return self._inner.get(url, headers=headers)

        def close(self) -> None:
            closed.append(True)
            self._inner.close()

    original_client = catalog_module.httpx.Client
    catalog_module.httpx.Client = _FakeClient  # type: ignore[misc]
    try:
        result = fetch_catalog(
            service,
            capability="llm",
            provider_id="bailian",
            api_key=SECRET_MASK,
        )
    finally:
        catalog_module.httpx.Client = original_client  # type: ignore[misc]

    assert result["source"] == "remote"
    assert captured.get("timeout") is not None
    assert closed == [True]


def test_native_asr_returns_preset_without_network(service: SettingsService) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, json={})

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            workspace_id="ws-123",
            client=client,
        )

    assert calls == []
    preset = get_preset("asr_cloud", "bailian")
    assert preset is not None
    assert result["source"] == "preset"
    assert result["models"] == preset["models"]
    assert result["voices"] == []
    assert result.get("warning")
    assert "Workspace ID" not in result["warning"]


def test_native_asr_warns_when_workspace_id_missing(service: SettingsService) -> None:
    with _client(lambda request: httpx.Response(500)) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "preset"
    assert "Workspace ID" in result.get("warning", "")


def test_native_asr_and_tts_include_request_model_without_duplicates(
    service: SettingsService,
) -> None:
    with _client(lambda request: httpx.Response(500)) as client:
        asr = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            model="custom-asr-model",
            client=client,
        )
        deduped = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="volcengine",
            model="doubao-seed-2-1-lite-260915",
            client=client,
        )
        tts = fetch_catalog(
            service,
            capability="tts_cloud",
            provider_id="volcengine",
            client=client,
        )
        custom_tts = fetch_catalog(
            service,
            capability="tts_cloud",
            provider_id="openai",
            model="tts-custom",
            client=client,
        )

    assert _model_ids(asr)[0] == "custom-asr-model"
    assert "qwen-audio-3.1-asr-flash" in _model_ids(asr)
    assert _model_ids(deduped).count("doubao-seed-2-1-lite-260915") == 1

    volc_tts = get_preset("tts_cloud", "volcengine")
    assert volc_tts is not None
    assert tts["models"] == volc_tts["models"]
    assert tts["voices"] == volc_tts["voices"]
    assert tts["source"] == "preset"

    assert custom_tts["source"] == "preset"
    assert _model_ids(custom_tts) == ["tts-custom"]
    assert custom_tts["voices"] == []
    assert "手动" in custom_tts.get("warning", "")


def test_bailian_tts_preset_includes_documented_default_voice(service: SettingsService) -> None:
    with _client(lambda request: httpx.Response(500)) as client:
        result = fetch_catalog(
            service,
            capability="tts_cloud",
            provider_id="bailian",
            workspace_id="ws-123",
            client=client,
        )

    assert result["source"] == "preset"
    voice_ids = [voice["id"] for voice in result["voices"]]
    assert "longanhuan_v3.1" in voice_ids
    assert _model_ids(result) == ["qwen-audio-3.1-tts-flash"]


@pytest.mark.parametrize(
    ("capability", "provider_id"),
    [
        ("not-a-capability", "openai"),
        ("llm", "unknown-provider"),
        ("asr_cloud", "deepseek"),
        ("tts_cloud", "deepseek"),
    ],
)
def test_invalid_capability_or_provider_is_rejected(
    service: SettingsService,
    capability: str,
    provider_id: str,
) -> None:
    with pytest.raises(ValidationError):
        fetch_catalog(service, capability=capability, provider_id=provider_id)


def test_missing_or_invalid_base_url_is_rejected(service: SettingsService) -> None:
    service.set_provider("llm", {"base_url": ""})
    with pytest.raises(ValidationError):
        fetch_catalog(service, capability="llm", provider_id="openai")

    with pytest.raises(ValidationError):
        fetch_catalog(
            service,
            capability="llm",
            provider_id="openai",
            base_url="ftp://example.com/v1",
        )

    with pytest.raises(ValidationError) as excinfo:
        fetch_catalog(
            service,
            capability="llm",
            provider_id="openai",
            base_url="https://alice:pw@example.com/v1",
        )
    assert "alice" not in str(excinfo.value)
    assert "pw@example" not in str(excinfo.value)


def test_request_base_url_overrides_stored(service: SettingsService) -> None:
    service.set_provider(
        "llm",
        {
            "provider_id": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-openai-secret",
            "model": "gpt-4o-mini",
        },
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "custom-model"}]})

    with _client(handler) as client:
        fetch_catalog(
            service,
            capability="llm",
            provider_id="openai",
            base_url="https://proxy.example.com/v1",
            api_key="sk-proxy-secret",
            client=client,
        )

    assert str(seen[0].url) == "https://proxy.example.com/v1/models"
    assert seen[0].headers["authorization"] == "Bearer sk-proxy-secret"


def test_catalog_events_are_logged_without_secrets(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_bailian_llm(service)
    events: list[dict[str, Any]] = []

    def fake_log_event(event: str, *, level: str = "info", message: str = "", **fields: Any) -> None:
        events.append({"event": event, "level": level, "message": message, **fields})

    monkeypatch.setattr(logging_module, "log_event", fake_log_event, raising=False)

    with _client(lambda request: httpx.Response(200, json={"data": [{"id": "qwen3.7-plus"}]})) as client:
        fetch_catalog(service, capability="llm", provider_id="bailian", client=client)
    with _client(lambda request: httpx.Response(500, json={})) as client:
        fetch_catalog(service, capability="llm", provider_id="bailian", client=client)

    serialized = json.dumps(events)
    assert "sk-bailian-secret" not in serialized
    assert all("api_key" not in event for event in events)
    resolved = [event for event in events if event["event"] == "settings.models.resolved"]
    assert {event["source"] for event in resolved} == {"remote", "preset"}
    failed = [event for event in events if event["event"] == "settings.models.fetch_failed"]
    assert failed and failed[0]["level"] == "warning"
    assert failed[0]["capability"] == "llm"
    assert failed[0]["provider_id"] == "bailian"

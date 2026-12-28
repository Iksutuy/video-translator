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


def _store_bailian_speech(
    service: SettingsService,
    capability: str,
    *,
    base_url: str = "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
    workspace_id: str = "ws-123",
    api_key: str = "sk-bailian-secret",
) -> None:
    """Persist a Bailian native ASR/TTS provider config for catalog tests."""

    model = "qwen-audio-3.1-asr-flash" if capability == "asr_cloud" else "qwen-audio-3.1-tts-flash"
    service.set_provider(
        capability,
        {
            "provider_id": "bailian",
            "base_url": base_url,
            "workspace_id": workspace_id,
            "api_key": api_key,
            "model": model,
        },
    )


def _bailian_model(
    model_id: str,
    *,
    name: str | None = None,
    request_modality: Any = None,
    response_modality: Any = None,
    capabilities: Any = None,
) -> dict[str, Any]:
    """Build one Bailian ``output.models[]`` entry for catalog tests."""

    item: dict[str, Any] = {"model": model_id}
    if name is not None:
        item["name"] = name
    if request_modality is not None or response_modality is not None:
        metadata: dict[str, Any] = {}
        if request_modality is not None:
            metadata["request_modality"] = request_modality
        if response_modality is not None:
            metadata["response_modality"] = response_modality
        item["inference_metadata"] = metadata
    if capabilities is not None:
        item["capabilities"] = capabilities
    return item


def _bailian_payload(
    models: list[Any],
    *,
    total: int | None = None,
    top_level_total: bool = False,
) -> dict[str, Any]:
    """Wrap model entries in the Bailian ``/api/v1/models`` response envelope."""

    output: dict[str, Any] = {"models": models}
    payload: dict[str, Any] = {"request_id": "req-test", "output": output}
    if total is not None:
        if top_level_total:
            payload["total"] = total
        else:
            output["total"] = total
    return payload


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


def test_bailian_asr_remote_filters_mixed_models_dedupes_and_keeps_current_model(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen3.7-plus",
                        name="Qwen3.7-Plus",
                        request_modality=["Text"],
                        response_modality=["Text"],
                    ),
                    _bailian_model(
                        "qwen-audio-3.1-tts-flash",
                        name="Qwen TTS",
                        request_modality="Text",
                        response_modality="Audio",
                    ),
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        name="Qwen ASR",
                        request_modality=["Audio"],
                        response_modality=["Text"],
                    ),
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        name="Duplicate ASR",
                        request_modality=["Audio"],
                        response_modality=["Text"],
                    ),
                    _bailian_model(
                        "paraformer-v2",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=4,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            model="custom-asr-model",
            client=client,
        )

    assert result == {
        "models": [
            {"id": "custom-asr-model", "label": "custom-asr-model"},
            {"id": "qwen-audio-3.1-asr-flash", "label": "Qwen ASR"},
            {"id": "paraformer-v2", "label": "paraformer-v2"},
        ],
        "voices": [],
        "source": "remote",
    }
    assert len(seen) == 1
    assert (
        str(seen[0].url)
        == "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?page_no=1&page_size=100"
    )
    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"
    assert "sk-bailian-secret" not in json.dumps(result)


def test_bailian_tts_remote_filters_models_and_keeps_preset_voices(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "tts_cloud")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen3.7-plus",
                        request_modality="text",
                        response_modality="text",
                    ),
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        request_modality="audio",
                        response_modality="text",
                    ),
                    _bailian_model(
                        "qwen-audio-3.1-tts-flash",
                        name="Qwen TTS",
                        request_modality=["Text"],
                        response_modality=["Audio"],
                    ),
                    _bailian_model(
                        "cosyvoice-v1",
                        name="CosyVoice",
                        request_modality="TEXT",
                        response_modality="audio",
                    ),
                ],
                total=4,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="tts_cloud",
            provider_id="bailian",
            client=client,
        )

    preset = get_preset("tts_cloud", "bailian")
    assert preset is not None
    assert result["source"] == "remote"
    assert _model_ids(result) == ["qwen-audio-3.1-tts-flash", "cosyvoice-v1"]
    assert result["models"][0] == {"id": "qwen-audio-3.1-tts-flash", "label": "Qwen TTS"}
    assert result["voices"] == preset["voices"]
    assert "音色" in result.get("warning", "")
    assert "预设" in result.get("warning", "")
    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"
    assert str(seen[0].url).startswith("https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?")


@pytest.mark.parametrize(
    ("request_modality", "response_modality"),
    [
        ("AUDIO", "Text"),
        (["Audio"], ["TEXT"]),
        ("audio, text", "text"),
    ],
)
def test_bailian_asr_remote_accepts_string_and_list_modalities(
    service: SettingsService,
    request_modality: Any,
    response_modality: Any,
) -> None:
    _store_bailian_speech(service, "asr_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        name="Qwen ASR",
                        request_modality=request_modality,
                        response_modality=response_modality,
                    ),
                    _bailian_model(
                        "qwen3.7-plus",
                        request_modality="text",
                        response_modality="text",
                    ),
                ],
                total=2,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["qwen-audio-3.1-asr-flash"]


def test_bailian_asr_remote_missing_metadata_uses_capability_and_name_fallback(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "asr_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model("qwen-audio-3.1-asr-flash", name="Qwen ASR"),
                    _bailian_model("internal-speech-model", capabilities=["ASR"]),
                    _bailian_model("qwen-audio-3.1-tts-flash", name="Qwen TTS"),
                    _bailian_model("qwen-audio-omni", name="Qwen Audio Omni"),
                    _bailian_model("voice-clone-model", capabilities=["tts"]),
                    _bailian_model(
                        "qwen3.7-plus",
                        name="Qwen3.7-Plus",
                        capabilities=["llm"],
                    ),
                    _bailian_model("mystery-model"),
                ],
                total=7,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["qwen-audio-3.1-asr-flash", "internal-speech-model"]


def test_bailian_tts_remote_missing_metadata_uses_capability_and_name_fallback(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "tts_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model("qwen-audio-3.1-asr-flash", name="Qwen ASR"),
                    _bailian_model("qwen-audio-tts-model", capabilities=["tts"]),
                    _bailian_model("cosyvoice-v1", name="CosyVoice"),
                    _bailian_model("qwen-audio-chat", capabilities=["llm"]),
                    _bailian_model("qwen3.7-plus"),
                    _bailian_model("mystery-model"),
                ],
                total=6,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="tts_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["qwen-audio-tts-model", "cosyvoice-v1"]


def test_bailian_remote_empty_models_falls_back_to_preset(service: SettingsService) -> None:
    _store_bailian_speech(service, "asr_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_bailian_payload([], total=0))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    preset = get_preset("asr_cloud", "bailian")
    assert preset is not None
    assert result["source"] == "preset"
    assert result["models"] == preset["models"]
    assert result["voices"] == []
    assert "未返回任何模型" in result.get("warning", "")


@pytest.mark.parametrize(
    ("capability", "label"),
    [("asr_cloud", "ASR"), ("tts_cloud", "TTS")],
)
def test_bailian_remote_no_matching_models_falls_back_to_preset(
    service: SettingsService,
    capability: str,
    label: str,
) -> None:
    _store_bailian_speech(service, capability)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen3.7-plus",
                        request_modality="text",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability=capability,
            provider_id="bailian",
            client=client,
        )

    preset = get_preset(capability, "bailian")
    assert preset is not None
    assert result["source"] == "preset"
    assert result["models"] == preset["models"]
    assert result["voices"] == preset["voices"]
    assert "没有适用于" in result.get("warning", "")
    assert label in result.get("warning", "")


@pytest.mark.parametrize("status", [401, 404, 500])
def test_bailian_remote_http_errors_fall_back_to_preset(
    service: SettingsService,
    status: int,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"code": "Denied", "message": "bad key"})

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    preset = get_preset("asr_cloud", "bailian")
    assert preset is not None
    assert result["source"] == "preset"
    assert result["models"] == preset["models"]
    assert "获取百炼模型列表失败" in result.get("warning", "")
    assert len(calls) == 1
    assert "ws-123.cn-beijing.maas.aliyuncs.com" in str(calls[0].url)
    assert "{WorkspaceId}" not in str(calls[0].url)


def test_bailian_remote_timeout_falls_back_to_preset(service: SettingsService) -> None:
    _store_bailian_speech(service, "asr_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "preset"
    assert "获取百炼模型列表失败" in result.get("warning", "")


def test_bailian_remote_exception_redacts_secrets_and_url_credentials(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "asr_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "failed for sk-bailian-secret via https://alice:pw@ws-123.cn-beijing.maas.aliyuncs.com"
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "preset"
    serialized = json.dumps(result)
    assert "sk-bailian-secret" not in serialized
    assert "alice:pw" not in serialized
    assert "sk-bailian-secret" not in result.get("warning", "")


def test_bailian_remote_exception_redacts_request_api_key(service: SettingsService) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("rejected sk-request-secret")

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            workspace_id="ws-123",
            api_key="sk-request-secret",
            client=client,
        )

    assert result["source"] == "preset"
    assert "sk-request-secret" not in json.dumps(result)


def test_bailian_missing_workspace_skips_request(service: SettingsService) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_bailian_payload([]))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            api_key="sk-request-secret",
            client=client,
        )

    assert calls == []
    assert result["source"] == "preset"
    assert "Workspace ID" in result.get("warning", "")


@pytest.mark.parametrize(
    "bad_workspace",
    ["ws 123", "ws-123.evil.com", "../ws", "-ws", "ws_123"],
)
def test_bailian_invalid_workspace_skips_request(
    service: SettingsService,
    bad_workspace: str,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_bailian_payload([]))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            workspace_id=bad_workspace,
            client=client,
        )

    assert calls == []
    assert result["source"] == "preset"
    assert "Workspace ID" in result.get("warning", "")
    assert "格式" in result.get("warning", "")


def test_bailian_missing_api_key_skips_request(service: SettingsService) -> None:
    _store_bailian_speech(service, "asr_cloud", api_key="")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_bailian_payload([]))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            workspace_id="ws-123",
            client=client,
        )

    assert calls == []
    assert result["source"] == "preset"
    warning = result.get("warning", "")
    assert "API Key" in warning
    assert "Workspace ID" not in warning
    assert "工作空间已变更" not in warning
    assert "重新输入" not in warning


@pytest.mark.parametrize(
    ("stored_base", "request_base"),
    [
        (
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/",
        ),
        (
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "https://ws-123.cn-beijing.maas.aliyuncs.com",
        ),
        (
            "https://ws-123.cn-beijing.maas.aliyuncs.com",
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
        ),
        (
            "https://ws-123.cn-beijing.maas.aliyuncs.com/",
            "https://ws-123.cn-beijing.maas.aliyuncs.com/",
        ),
    ],
)
def test_bailian_stored_key_reused_across_placeholder_and_resolved_base(
    service: SettingsService,
    stored_base: str,
    request_base: str,
) -> None:
    _store_bailian_speech(service, "asr_cloud", base_url=stored_base)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url=request_base,
            api_key=SECRET_MASK,
            workspace_id="ws-123",
            client=client,
        )

    assert result["source"] == "remote"
    assert len(seen) == 1
    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"
    assert (
        str(seen[0].url)
        == "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?page_no=1&page_size=100"
    )


def test_bailian_stored_key_not_reused_for_different_workspace_host(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_bailian_payload([]))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url="https://ws-999.cn-beijing.maas.aliyuncs.com",
            workspace_id="ws-999",
            api_key=SECRET_MASK,
            client=client,
        )

    assert calls == []
    assert result["source"] == "preset"
    warning = result.get("warning", "")
    assert "API Key" in warning
    assert "工作空间已变更" in warning
    assert "重新输入" in warning
    assert "sk-bailian-secret" not in json.dumps(result)


def test_bailian_stored_key_not_reused_for_different_workspace_placeholder_request(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_bailian_payload([]))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            workspace_id="ws-999",
            api_key=SECRET_MASK,
            client=client,
        )

    assert calls == []
    assert result["source"] == "preset"
    warning = result.get("warning", "")
    assert "API Key" in warning
    assert "工作空间已变更" in warning
    assert "重新输入" in warning
    assert "sk-bailian-secret" not in json.dumps(result)


@pytest.mark.parametrize("stored_base", [None, ""])
def test_bailian_stored_key_reused_with_preset_base_when_stored_base_is_default(
    service: SettingsService,
    stored_base: str | None,
) -> None:
    payload: dict[str, Any] = {
        "provider_id": "bailian",
        "workspace_id": "ws-123",
        "api_key": "sk-bailian-secret",
        "model": "qwen-audio-3.1-asr-flash",
    }
    if stored_base is not None:
        payload["base_url"] = stored_base
    service.set_provider("asr_cloud", payload)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert len(seen) == 1
    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"
    assert (
        str(seen[0].url)
        == "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?page_no=1&page_size=100"
    )


@pytest.mark.parametrize(
    ("base_url", "expected_url"),
    [
        (
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/",
            "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?page_no=1&page_size=100",
        ),
        (
            "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/",
            "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?page_no=1&page_size=100",
        ),
        (
            "https://proxy.example.com/bailian/",
            "https://proxy.example.com/bailian/api/v1/models?page_no=1&page_size=100",
        ),
    ],
)
def test_bailian_remote_normalizes_base_url_trailing_slash_and_api_path(
    service: SettingsService,
    base_url: str,
    expected_url: str,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url=base_url,
            workspace_id="ws-123",
            api_key="sk-request-secret",
            client=client,
        )

    assert result["source"] == "remote"
    assert str(seen[0].url) == expected_url


def test_bailian_remote_uses_preset_base_when_stored_provider_differs(
    service: SettingsService,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            workspace_id="ws-123",
            api_key="sk-request-secret",
            client=client,
        )

    assert result["source"] == "remote"
    assert (
        str(seen[0].url)
        == "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1/models?page_no=1&page_size=100"
    )
    assert seen[0].headers["authorization"] == "Bearer sk-request-secret"


def test_bailian_remote_current_model_is_not_duplicated(service: SettingsService) -> None:
    _store_bailian_speech(service, "asr_cloud")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        name="Qwen ASR",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            model="qwen-audio-3.1-asr-flash",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["qwen-audio-3.1-asr-flash"]
    assert result["models"] == [{"id": "qwen-audio-3.1-asr-flash", "label": "Qwen ASR"}]


@pytest.mark.parametrize("top_level_total", [False, True])
def test_bailian_remote_paginates_until_total_reached(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
    top_level_total: bool,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    monkeypatch.setattr(catalog_module, "_BAILIAN_PAGE_SIZE", 2)
    pages = {
        1: _bailian_payload(
            [
                _bailian_model("asr-1", request_modality="audio", response_modality="text"),
                _bailian_model("asr-2", request_modality="audio", response_modality="text"),
            ],
            total=5,
            top_level_total=top_level_total,
        ),
        2: _bailian_payload(
            [
                _bailian_model("asr-3", request_modality="audio", response_modality="text"),
                _bailian_model("asr-4", request_modality="audio", response_modality="text"),
            ],
            total=5,
            top_level_total=top_level_total,
        ),
        3: _bailian_payload(
            [
                _bailian_model("asr-5", request_modality="audio", response_modality="text"),
            ],
            total=5,
            top_level_total=top_level_total,
        ),
    }
    requested_pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page_no = int(request.url.params["page_no"])
        requested_pages.append(page_no)
        return httpx.Response(200, json=pages[page_no])

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["asr-1", "asr-2", "asr-3", "asr-4", "asr-5"]
    assert requested_pages == [1, 2, 3]


def test_bailian_remote_without_total_stops_on_short_page(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    monkeypatch.setattr(catalog_module, "_BAILIAN_PAGE_SIZE", 2)
    pages = {
        1: _bailian_payload(
            [
                _bailian_model("asr-1", request_modality="audio", response_modality="text"),
                _bailian_model("asr-2", request_modality="audio", response_modality="text"),
            ],
        ),
        2: _bailian_payload(
            [
                _bailian_model("asr-3", request_modality="audio", response_modality="text"),
            ],
        ),
    }
    requested_pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page_no = int(request.url.params["page_no"])
        requested_pages.append(page_no)
        return httpx.Response(200, json=pages[page_no])

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["asr-1", "asr-2", "asr-3"]
    assert requested_pages == [1, 2]


def test_bailian_remote_pagination_caps_pages(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    monkeypatch.setattr(catalog_module, "_BAILIAN_PAGE_SIZE", 2)
    monkeypatch.setattr(catalog_module, "_BAILIAN_MAX_PAGES", 3)
    requested_pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page_no = int(request.url.params["page_no"])
        requested_pages.append(page_no)
        models = [
            _bailian_model(
                f"asr-{page_no}-{index}",
                request_modality="audio",
                response_modality="text",
            )
            for index in range(2)
        ]
        return httpx.Response(200, json=_bailian_payload(models, total=100))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert len(_model_ids(result)) == 6
    assert requested_pages == [1, 2, 3]
    warning = result.get("warning", "")
    assert "不完整" in warning
    assert "分页上限" in warning
    assert "6 个模型" in warning


def test_bailian_remote_continues_past_server_capped_short_pages_when_total_known(
    service: SettingsService,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    pages = {
        1: _bailian_payload(
            [
                _bailian_model("asr-1", request_modality="audio", response_modality="text"),
                _bailian_model("asr-2", request_modality="audio", response_modality="text"),
            ],
            total=5,
        ),
        2: _bailian_payload(
            [
                _bailian_model("asr-3", request_modality="audio", response_modality="text"),
                _bailian_model("asr-4", request_modality="audio", response_modality="text"),
            ],
            total=5,
        ),
        3: _bailian_payload(
            [
                _bailian_model("asr-5", request_modality="audio", response_modality="text"),
            ],
            total=5,
        ),
    }
    requested_pages: list[int] = []
    requested_page_sizes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page_no = int(request.url.params["page_no"])
        requested_pages.append(page_no)
        requested_page_sizes.append(request.url.params["page_size"])
        return httpx.Response(200, json=pages[page_no])

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["asr-1", "asr-2", "asr-3", "asr-4", "asr-5"]
    assert requested_pages == [1, 2, 3]
    assert requested_page_sizes == ["100", "100", "100"]
    assert "warning" not in result


def test_bailian_remote_deadline_truncation_warns_with_partial_models(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    monkeypatch.setattr(catalog_module, "_BAILIAN_PAGE_SIZE", 2)
    clock = iter([0.0, 0.0, 1.0, 100.0])
    monkeypatch.setattr(catalog_module, "_monotonic", lambda: next(clock, 100.0))
    requested_pages: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page_no = int(request.url.params["page_no"])
        requested_pages.append(page_no)
        models = [
            _bailian_model(
                f"asr-{page_no}-{index}",
                request_modality="audio",
                response_modality="text",
            )
            for index in range(2)
        ]
        return httpx.Response(200, json=_bailian_payload(models, total=100))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            client=client,
        )

    assert result["source"] == "remote"
    assert _model_ids(result) == ["asr-1-0", "asr-1-1", "asr-2-0", "asr-2-1"]
    assert requested_pages == [1, 2]
    warning = result.get("warning", "")
    assert "不完整" in warning
    assert "总时限" in warning
    assert "4 个模型" in warning


def test_bailian_remote_client_is_created_with_timeout_and_closed(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    real_client = httpx.Client
    captured: dict[str, Any] = {}
    closed: list[bool] = []

    class _FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)
            self._inner = real_client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(
                        200,
                        json=_bailian_payload(
                            [
                                _bailian_model(
                                    "qwen-audio-3.1-asr-flash",
                                    request_modality="audio",
                                    response_modality="text",
                                ),
                            ],
                            total=1,
                        ),
                    )
                )
            )

        def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
            return self._inner.get(url, headers=headers)

        def close(self) -> None:
            closed.append(True)
            self._inner.close()

    monkeypatch.setattr(catalog_module.httpx, "Client", _FakeClient)
    result = fetch_catalog(service, capability="asr_cloud", provider_id="bailian")

    assert result["source"] == "remote"
    assert captured.get("timeout") is not None
    assert closed == [True]


def test_bailian_unknown_placeholder_in_base_url_skips_request(service: SettingsService) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_bailian_payload([]))

    with _client(handler) as client:
        result = fetch_catalog(
            service,
            capability="asr_cloud",
            provider_id="bailian",
            base_url="https://{WorkspaceId}.{Region}.example.com",
            workspace_id="ws-123",
            api_key="sk-request-secret",
            client=client,
        )

    assert calls == []
    assert result["source"] == "preset"
    assert "服务地址" in result.get("warning", "")
    assert "{Region}" not in json.dumps(result)


def test_bailian_catalog_events_are_logged_without_secrets(
    service: SettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_bailian_speech(service, "asr_cloud")
    events: list[dict[str, Any]] = []

    def fake_log_event(
        event: str, *, level: str = "info", message: str = "", **fields: Any
    ) -> None:
        events.append({"event": event, "level": level, "message": message, **fields})

    monkeypatch.setattr(logging_module, "log_event", fake_log_event, raising=False)

    with _client(
        lambda request: httpx.Response(
            200,
            json=_bailian_payload(
                [
                    _bailian_model(
                        "qwen-audio-3.1-asr-flash",
                        request_modality="audio",
                        response_modality="text",
                    ),
                ],
                total=1,
            ),
        )
    ) as client:
        fetch_catalog(service, capability="asr_cloud", provider_id="bailian", client=client)
    with _client(lambda request: httpx.Response(500, json={})) as client:
        fetch_catalog(service, capability="asr_cloud", provider_id="bailian", client=client)

    serialized = json.dumps(events)
    assert "sk-bailian-secret" not in serialized
    assert all("api_key" not in event for event in events)
    resolved = [event for event in events if event["event"] == "settings.models.resolved"]
    assert {event["source"] for event in resolved} == {"remote", "preset"}
    failed = [event for event in events if event["event"] == "settings.models.fetch_failed"]
    assert failed and failed[0]["level"] == "warning"
    assert failed[0]["capability"] == "asr_cloud"
    assert failed[0]["provider_id"] == "bailian"

"""API tests for provider presets, settings schema fields and model catalog."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient

from tests.fakes import FakeBackend
from vidtrans.api.app import create_app
from vidtrans.config import Settings
from vidtrans.providers.presets import get_preset
from vidtrans.services.settings_service import SECRET_MASK

DASHSCOPE_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def make_client(
    settings: Settings,
    catalog_client: httpx.Client | None = None,
) -> TestClient:
    app = create_app(settings, providers=FakeBackend())
    if catalog_client is not None:
        app.state.model_catalog_client = catalog_client
    return TestClient(app)


def _catalog_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _save_bailian_llm(client: TestClient, api_key: str = "sk-bailian-secret") -> None:
    response = client.put(
        "/api/v1/settings",
        json={
            "providers": {
                "llm": {
                    "provider_id": "bailian",
                    "base_url": DASHSCOPE_BASE,
                    "api_key": api_key,
                    "model": "qwen3.7-plus",
                }
            }
        },
    )
    assert response.status_code == 200


def test_presets_endpoint_returns_grouped_registry(settings: Settings) -> None:
    client = make_client(settings)
    response = client.get("/api/v1/settings/presets")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"llm", "asr_cloud", "tts_cloud"}

    llm = {preset["id"]: preset for preset in data["llm"]}
    assert set(llm) == {"bailian", "volcengine", "deepseek", "openai"}
    assert llm["bailian"]["base_url"] == DASHSCOPE_BASE
    assert llm["bailian"]["protocol"] == "openai"
    assert llm["volcengine"]["base_url"] == "https://ark.cn-beijing.volces.com/api/v3"
    assert llm["deepseek"]["base_url"] == "https://api.deepseek.com"

    asr = {preset["id"]: preset for preset in data["asr_cloud"]}
    assert asr["bailian"]["protocol"] == "bailian_asr"
    assert asr["bailian"]["fields"] == ["workspace_id"]
    assert asr["volcengine"]["protocol"] == "volcengine_ark_asr"

    tts = {preset["id"]: preset for preset in data["tts_cloud"]}
    assert tts["bailian"]["default_voice"] == "longanhuan_v3.1"
    assert tts["volcengine"]["default_voice"] == "multi_female_tuanzi_v3_uranus_bigtts"
    for preset in data["llm"] + data["asr_cloud"] + data["tts_cloud"]:
        assert "docs_url" in preset and "notes" in preset


def test_settings_defaults_and_new_fields_round_trip(settings: Settings) -> None:
    client = make_client(settings)
    providers = client.get("/api/v1/settings").json()["providers"]
    for name in ("llm", "asr_cloud", "tts_cloud"):
        assert providers[name]["provider_id"] == "openai"
    assert "workspace_id" not in providers["llm"]
    assert providers["asr_cloud"]["workspace_id"] == ""
    assert providers["tts_cloud"]["workspace_id"] == ""
    assert providers["llm"]["base_url"] == "https://api.openai.com/v1"
    assert providers["asr_cloud"]["model"] == "whisper-1"
    assert providers["tts_cloud"]["model"] == "tts-1"
    assert providers["tts_cloud"]["default_voice"] == "alloy"

    updated = client.put(
        "/api/v1/settings",
        json={
            "providers": {
                "asr_cloud": {
                    "provider_id": "bailian",
                    "workspace_id": "ws-123",
                    "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
                    "api_key": "sk-asr-secret",
                    "model": "qwen-audio-3.1-asr-flash",
                }
            }
        },
    )
    assert updated.status_code == 200
    asr = updated.json()["providers"]["asr_cloud"]
    assert asr["provider_id"] == "bailian"
    assert asr["workspace_id"] == "ws-123"
    assert asr["api_key"] == SECRET_MASK

    app = client.app
    stored = app.state.settings_service.get_provider("asr_cloud")
    assert stored["api_key"] == "sk-asr-secret"
    assert stored["provider_id"] == "bailian"
    assert stored["workspace_id"] == "ws-123"

    fetched = client.get("/api/v1/settings").json()["providers"]["asr_cloud"]
    assert fetched["provider_id"] == "bailian"
    assert fetched["workspace_id"] == "ws-123"
    assert fetched["api_key"] == SECRET_MASK

    # Legacy payloads without provider_id/workspace_id still save and default to custom OpenAI.
    legacy = client.put(
        "/api/v1/settings",
        json={"providers": {"llm": {"api_key": "sk-legacy", "model": "gpt-4o-mini"}}},
    )
    assert legacy.status_code == 200
    assert legacy.json()["providers"]["llm"]["provider_id"] == "openai"
    assert app.state.settings_service.get_provider("llm")["api_key"] == "sk-legacy"


def test_put_settings_rejects_unknown_provider_id(settings: Settings) -> None:
    client = make_client(settings)
    response = client.put(
        "/api/v1/settings",
        json={"providers": {"llm": {"provider_id": "unknown", "api_key": "sk-nope"}}},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    stored = client.app.state.settings_service.get_provider("llm")
    assert stored["provider_id"] == "openai"
    assert stored["api_key"] == ""


def test_models_endpoint_remote_success_uses_stored_key(settings: Settings) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "qwen3.7-plus"},
                    {"id": "qwen3.8-flash"},
                    {"id": "qwen3.7-plus"},
                    {"id": "qwen4-max"},
                ]
            },
        )

    with _catalog_client(handler) as catalog_client:
        client = make_client(settings, catalog_client)
        _save_bailian_llm(client)
        response = client.post(
            "/api/v1/settings/models",
            json={"capability": "llm", "provider_id": "bailian", "api_key": SECRET_MASK},
        )

    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "remote"
    assert [model["id"] for model in data["models"]] == [
        "qwen3.7-plus",
        "qwen3.8-flash",
        "qwen4-max",
    ]
    assert data["voices"] == []
    assert "warning" not in data
    assert "sk-bailian-secret" not in json.dumps(data)
    assert str(seen[0].url) == f"{DASHSCOPE_BASE}/models"
    assert seen[0].headers["authorization"] == "Bearer sk-bailian-secret"


def test_models_endpoint_failure_falls_back_with_redacted_warning(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connect failed for sk-bailian-secret")

    with _catalog_client(handler) as catalog_client:
        client = make_client(settings, catalog_client)
        _save_bailian_llm(client)
        response = client.post(
            "/api/v1/settings/models",
            json={"capability": "llm", "provider_id": "bailian", "api_key": SECRET_MASK},
        )

    assert response.status_code == 200
    data = response.json()
    preset = get_preset("llm", "bailian")
    assert preset is not None
    assert data["source"] == "preset"
    assert data["models"] == preset["models"]
    assert data["warning"]
    assert "sk-bailian-secret" not in json.dumps(data)


def test_models_endpoint_native_presets_skip_network_and_validation(settings: Settings) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise AssertionError("native presets must not call the network")

    with _catalog_client(handler) as catalog_client:
        client = make_client(settings, catalog_client)

        asr = client.post(
            "/api/v1/settings/models",
            json={
                "capability": "asr_cloud",
                "provider_id": "bailian",
                "workspace_id": "ws-123",
            },
        )
        assert asr.status_code == 200
        asr_data = asr.json()
        assert asr_data["source"] == "preset"
        assert [model["id"] for model in asr_data["models"]] == ["qwen-audio-3.1-asr-flash"]
        assert asr_data["voices"] == []

        tts = client.post(
            "/api/v1/settings/models",
            json={"capability": "tts_cloud", "provider_id": "volcengine"},
        )
        assert tts.status_code == 200
        tts_data = tts.json()
        assert tts_data["source"] == "preset"
        assert tts_data["voices"][0]["id"] == "multi_female_tuanzi_v3_uranus_bigtts"

        custom = client.post(
            "/api/v1/settings/models",
            json={
                "capability": "asr_cloud",
                "provider_id": "openai",
                "model": "my-whisper-model",
            },
        )
        assert custom.status_code == 200
        assert custom.json()["models"] == [
            {"id": "my-whisper-model", "label": "my-whisper-model"}
        ]

        bad_capability = client.post(
            "/api/v1/settings/models",
            json={"capability": "upload", "provider_id": "openai"},
        )
        assert bad_capability.status_code == 400
        assert bad_capability.json()["code"] == "validation_error"

        bad_provider = client.post(
            "/api/v1/settings/models",
            json={"capability": "asr_cloud", "provider_id": "deepseek"},
        )
        assert bad_provider.status_code == 400
        assert bad_provider.json()["code"] == "validation_error"

    assert calls == []


def test_models_endpoint_rejects_missing_base_url(settings: Settings) -> None:
    client = make_client(settings)
    client.put(
        "/api/v1/settings",
        json={"providers": {"asr_cloud": {"base_url": ""}}},
    )
    response = client.post(
        "/api/v1/settings/models",
        json={"capability": "asr_cloud", "provider_id": "openai"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"

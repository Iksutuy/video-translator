"""Preset registry contract tests for LLM, ASR and TTS providers."""

from __future__ import annotations

import pytest

from vidtrans.providers.presets import (
    CAPABILITY_PRESETS,
    get_preset,
    get_presets,
    presets_payload,
)

PRESET_KEYS = {
    "id",
    "label",
    "protocol",
    "base_url",
    "models",
    "default_model",
    "voices",
    "default_voice",
    "fields",
    "docs_url",
    "notes",
}


def _by_id(capability: str) -> dict[str, dict]:
    return {preset["id"]: preset for preset in get_presets(capability)}


def _model_ids(preset: dict) -> list[str]:
    return [model["id"] for model in preset["models"]]


def _voice_ids(preset: dict) -> list[str]:
    return [voice["id"] for voice in preset["voices"]]


def test_registry_shape_is_consistent() -> None:
    assert set(CAPABILITY_PRESETS) == {"llm", "asr_cloud", "tts_cloud"}
    for capability in CAPABILITY_PRESETS:
        presets = get_presets(capability)
        assert presets, capability
        ids = [preset["id"] for preset in presets]
        assert len(ids) == len(set(ids))
        for preset in presets:
            assert set(preset) == PRESET_KEYS
            assert preset["id"] and preset["label"]
            assert preset["protocol"] in {
                "openai",
                "bailian_asr",
                "volcengine_ark_asr",
                "bailian_tts",
                "volcengine_tts",
            }
            assert preset["base_url"].startswith("https://")
            assert preset["docs_url"].startswith("https://")
            assert preset["notes"]
            assert isinstance(preset["fields"], list)
            assert set(preset["fields"]) <= {"workspace_id"}
            for model in preset["models"]:
                assert set(model) == {"id", "label"}
                assert model["id"] and model["label"]
            for voice in preset["voices"]:
                assert set(voice) == {"id", "label"}
                assert voice["id"] and voice["label"]
            if preset["models"]:
                assert preset["default_model"] in _model_ids(preset)
            else:
                assert preset["default_model"] == ""
            if preset["voices"]:
                assert preset["default_voice"] in _voice_ids(preset)
            else:
                assert preset["default_voice"] == ""


def test_llm_presets_match_researched_providers() -> None:
    presets = _by_id("llm")
    assert set(presets) == {"bailian", "volcengine", "deepseek", "openai"}

    bailian = presets["bailian"]
    assert bailian["protocol"] == "openai"
    assert bailian["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert _model_ids(bailian) == [
        "qwen3.7-plus",
        "qwen3.8-flash",
        "qwen4-max",
        "qwen3.8-max",
    ]
    assert bailian["default_model"] == "qwen3.7-plus"
    assert bailian["fields"] == []
    assert bailian["voices"] == []
    assert bailian["default_voice"] == ""

    volcengine = presets["volcengine"]
    assert volcengine["protocol"] == "openai"
    assert volcengine["base_url"] == "https://ark.cn-beijing.volces.com/api/v3"
    assert _model_ids(volcengine) == [
        "doubao-seed-2-2-turbo-261215",
        "doubao-seed-2-1-pro-260915",
        "doubao-seed-2-1-lite-260915",
    ]
    assert volcengine["default_model"] == "doubao-seed-2-2-turbo-261215"
    assert volcengine["fields"] == []

    deepseek = presets["deepseek"]
    assert deepseek["protocol"] == "openai"
    assert deepseek["base_url"] == "https://api.deepseek.com"
    assert _model_ids(deepseek) == ["deepseek-flash", "deepseek-v4-pro"]
    assert deepseek["default_model"] == "deepseek-flash"
    assert deepseek["fields"] == []
    assert "仅" in deepseek["notes"] or "LLM" in deepseek["notes"]

    custom = presets["openai"]
    assert custom["protocol"] == "openai"
    assert custom["base_url"] == "https://api.openai.com/v1"
    assert custom["models"] == []
    assert custom["default_model"] == ""
    assert custom["fields"] == []


def test_asr_cloud_presets_match_researched_providers() -> None:
    presets = _by_id("asr_cloud")
    assert set(presets) == {"bailian", "volcengine", "openai"}

    bailian = presets["bailian"]
    assert bailian["protocol"] == "bailian_asr"
    assert bailian["base_url"] == "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com"
    assert _model_ids(bailian) == ["qwen-audio-3.1-asr-flash"]
    assert bailian["default_model"] == "qwen-audio-3.1-asr-flash"
    assert bailian["fields"] == ["workspace_id"]
    assert "Workspace" in bailian["notes"]

    volcengine = presets["volcengine"]
    assert volcengine["protocol"] == "volcengine_ark_asr"
    assert volcengine["base_url"] == "https://ark.cn-beijing.volces.com/api/v3"
    assert _model_ids(volcengine) == [
        "doubao-seed-2-1-lite-260915",
        "doubao-seed-2-1-pro-260915",
        "doubao-seed-2-2-turbo-261215",
    ]
    assert volcengine["default_model"] == "doubao-seed-2-1-lite-260915"
    assert volcengine["fields"] == []

    custom = presets["openai"]
    assert custom["protocol"] == "openai"
    assert custom["base_url"] == "https://api.openai.com/v1"
    assert custom["models"] == []
    assert custom["default_model"] == ""
    assert custom["fields"] == []


def test_tts_cloud_presets_match_researched_providers() -> None:
    presets = _by_id("tts_cloud")
    assert set(presets) == {"bailian", "volcengine", "openai"}

    bailian = presets["bailian"]
    assert bailian["protocol"] == "bailian_tts"
    assert bailian["base_url"] == "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com"
    assert _model_ids(bailian) == ["qwen-audio-3.1-tts-flash"]
    assert bailian["default_model"] == "qwen-audio-3.1-tts-flash"
    assert bailian["default_voice"] == "longanhuan_v3.1"
    assert "longanhuan_v3.1" in _voice_ids(bailian)
    assert bailian["fields"] == ["workspace_id"]
    assert "Workspace" in bailian["notes"]

    volcengine = presets["volcengine"]
    assert volcengine["protocol"] == "volcengine_tts"
    assert volcengine["base_url"] == "https://voice.cn-beijing.volces.com"
    assert _model_ids(volcengine) == ["doubao-seed-tts-3.0"]
    assert volcengine["default_model"] == "doubao-seed-tts-3.0"
    assert volcengine["default_voice"] == "multi_female_tuanzi_v3_uranus_bigtts"
    assert "multi_female_tuanzi_v3_uranus_bigtts" in _voice_ids(volcengine)
    assert volcengine["fields"] == []

    custom = presets["openai"]
    assert custom["protocol"] == "openai"
    assert custom["base_url"] == "https://api.openai.com/v1"
    assert custom["models"] == []
    assert custom["voices"] == []
    assert custom["default_voice"] == ""
    assert custom["fields"] == []


def test_deepseek_is_llm_only() -> None:
    assert "deepseek" not in _by_id("asr_cloud")
    assert "deepseek" not in _by_id("tts_cloud")


def test_helpers_return_defensive_copies() -> None:
    payload = presets_payload()
    assert set(payload) == set(CAPABILITY_PRESETS)
    assert payload["llm"] == get_presets("llm")

    payload["llm"][0]["models"].append({"id": "injected", "label": "Injected"})
    payload["llm"].clear()
    fresh = get_presets("llm")
    assert fresh
    assert all(model["id"] != "injected" for model in fresh[0]["models"])

    preset = get_preset("llm", "bailian")
    assert preset is not None
    preset["models"].clear()
    again = get_preset("llm", "bailian")
    assert again is not None and again["models"]

    assert get_preset("llm", "missing") is None
    assert get_preset("unknown", "bailian") is None
    with pytest.raises(KeyError):
        get_presets("unknown")

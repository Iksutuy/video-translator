"""Provider preset registry for LLM, cloud ASR and cloud TTS capabilities.

Presets are plain JSON-ready mappings exposed by ``GET /api/v1/settings/presets``
and consumed by the model catalog service and native provider factories. The
registry itself is immutable-by-convention (tuples); helpers hand out deep copies
so callers cannot mutate shared data.
"""

from __future__ import annotations

import copy
from typing import Any

CAPABILITIES: tuple[str, ...] = ("llm", "asr_cloud", "tts_cloud")
DEFAULT_PROVIDER_ID = "openai"

_BAILIAN_DOCS = "https://help.aliyun.com/zh/model-studio/"
_VOLCENGINE_ARK_DOCS = "https://www.volcengine.com/docs/82379"
_VOLCENGINE_SPEECH_DOCS = "https://www.volcengine.com/docs/6561"
_DEEPSEEK_DOCS = "https://api-docs.deepseek.com/"
_OPENAI_DOCS = "https://platform.openai.com/docs/api-reference"

def _openai_compatible_preset(notes: str) -> dict[str, Any]:
    """Build the custom OpenAI-compatible preset with fresh mutable containers."""
    return {
        "id": DEFAULT_PROVIDER_ID,
        "label": "自定义 OpenAI 兼容",
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "models": [],
        "default_model": "",
        "voices": [],
        "default_voice": "",
        "fields": [],
        "docs_url": _OPENAI_DOCS,
        "notes": notes,
    }

CAPABILITY_PRESETS: dict[str, tuple[dict[str, Any], ...]] = {
    "llm": (
        {
            "id": "bailian",
            "label": "阿里云百炼",
            "protocol": "openai",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "models": [
                {"id": "qwen3.7-plus", "label": "Qwen3.7-Plus"},
                {"id": "qwen3.8-flash", "label": "Qwen3.8-Flash"},
                {"id": "qwen4-max", "label": "Qwen4-Max"},
                {"id": "qwen3.8-max", "label": "Qwen3.8-Max"},
            ],
            "default_model": "qwen3.7-plus",
            "voices": [],
            "default_voice": "",
            "fields": [],
            "docs_url": _BAILIAN_DOCS,
            "notes": "OpenAI 兼容接口，支持自动拉取模型列表",
        },
        {
            "id": "volcengine",
            "label": "火山方舟",
            "protocol": "openai",
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "models": [
                {"id": "doubao-seed-2-2-turbo-261215", "label": "Doubao Seed 2.2 Turbo"},
                {"id": "doubao-seed-2-1-pro-260915", "label": "Doubao Seed 2.1 Pro"},
                {"id": "doubao-seed-2-1-lite-260915", "label": "Doubao Seed 2.1 Lite"},
            ],
            "default_model": "doubao-seed-2-2-turbo-261215",
            "voices": [],
            "default_voice": "",
            "fields": [],
            "docs_url": _VOLCENGINE_ARK_DOCS,
            "notes": "OpenAI 兼容接口（方舟 Ark /api/v3），支持自动拉取模型列表",
        },
        {
            "id": "deepseek",
            "label": "DeepSeek",
            "protocol": "openai",
            "base_url": "https://api.deepseek.com",
            "models": [
                {"id": "deepseek-flash", "label": "DeepSeek Flash"},
                {"id": "deepseek-v4-pro", "label": "DeepSeek V4 Pro"},
            ],
            "default_model": "deepseek-flash",
            "voices": [],
            "default_voice": "",
            "fields": [],
            "docs_url": _DEEPSEEK_DOCS,
            "notes": "OpenAI 兼容接口；仅支持 LLM，不提供原生 ASR/TTS",
        },
        _openai_compatible_preset("自定义 OpenAI 兼容服务，可自动拉取模型列表"),
    ),
    "asr_cloud": (
        {
            "id": "bailian",
            "label": "阿里云百炼 ASR",
            "protocol": "bailian_asr",
            "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "models": [
                {"id": "qwen-audio-3.1-asr-flash", "label": "Qwen-Audio-3.1-ASR-Flash"},
            ],
            "default_model": "qwen-audio-3.1-asr-flash",
            "voices": [],
            "default_voice": "",
            "fields": ["workspace_id"],
            "docs_url": _BAILIAN_DOCS,
            "notes": "原生接口，需填写业务空间 ID（Workspace ID）",
        },
        {
            "id": "volcengine",
            "label": "火山方舟 ASR",
            "protocol": "volcengine_ark_asr",
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "models": [
                {"id": "doubao-seed-2-1-lite-260915", "label": "Doubao Seed 2.1 Lite"},
                {"id": "doubao-seed-2-1-pro-260915", "label": "Doubao Seed 2.1 Pro"},
                {"id": "doubao-seed-2-2-turbo-261215", "label": "Doubao Seed 2.2 Turbo"},
            ],
            "default_model": "doubao-seed-2-1-lite-260915",
            "voices": [],
            "default_voice": "",
            "fields": [],
            "docs_url": _VOLCENGINE_ARK_DOCS,
            "notes": "Ark Responses 接口，无时间戳（按块生成近似时间轴）",
        },
        _openai_compatible_preset("OpenAI 兼容 /audio/transcriptions 接口，请手动填写模型 ID"),
    ),
    "tts_cloud": (
        {
            "id": "bailian",
            "label": "阿里云百炼 TTS",
            "protocol": "bailian_tts",
            "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
            "models": [
                {"id": "qwen-audio-3.1-tts-flash", "label": "Qwen-Audio-3.1-TTS-Flash"},
            ],
            "default_model": "qwen-audio-3.1-tts-flash",
            "voices": [
                {"id": "longanhuan_v3.1", "label": "龙安欢 v3.1"},
            ],
            "default_voice": "longanhuan_v3.1",
            "fields": ["workspace_id"],
            "docs_url": _BAILIAN_DOCS,
            "notes": "原生接口，需填写业务空间 ID（Workspace ID）",
        },
        {
            "id": "volcengine",
            "label": "火山语音 TTS",
            "protocol": "volcengine_tts",
            "base_url": "https://voice.cn-beijing.volces.com",
            "models": [
                {"id": "doubao-seed-tts-3.0", "label": "Doubao Seed TTS 3.0"},
            ],
            "default_model": "doubao-seed-tts-3.0",
            "voices": [
                {
                    "id": "multi_female_tuanzi_v3_uranus_bigtts",
                    "label": "团子·多音色女声 v3",
                },
            ],
            "default_voice": "multi_female_tuanzi_v3_uranus_bigtts",
            "fields": [],
            "docs_url": _VOLCENGINE_SPEECH_DOCS,
            "notes": "原生语音接口，按 voice_id 流式合成",
        },
        _openai_compatible_preset("OpenAI 兼容 /audio/speech 接口，请手动填写模型与音色"),
    ),
}


def get_presets(capability: str) -> list[dict[str, Any]]:
    """Return deep copies of every preset registered for ``capability``.

    Args:
        capability: One of ``llm``, ``asr_cloud`` or ``tts_cloud``.
    Returns:
        A fresh list of JSON-ready preset dicts.
    Raises:
        KeyError: When ``capability`` is not a known provider capability.
    """

    if capability not in CAPABILITY_PRESETS:
        raise KeyError(capability)
    return [copy.deepcopy(preset) for preset in CAPABILITY_PRESETS[capability]]


def get_preset(capability: str, provider_id: str) -> dict[str, Any] | None:
    """Return a deep copy of one preset, or ``None`` when capability/id is unknown.

    Args:
        capability: Provider capability name.
        provider_id: Preset identifier (for example ``bailian`` or ``openai``).
    Returns:
        The matching preset dict copy, or ``None`` if either part is unknown.
    """

    presets = CAPABILITY_PRESETS.get(capability)
    if not presets:
        return None
    for preset in presets:
        if preset["id"] == provider_id:
            return copy.deepcopy(preset)
    return None


def preset_ids(capability: str) -> set[str]:
    """Return the known preset identifiers for ``capability`` (empty when unknown)."""

    return {preset["id"] for preset in CAPABILITY_PRESETS.get(capability, ())}


def presets_payload() -> dict[str, list[dict[str, Any]]]:
    """Return all presets grouped by capability for the settings API response."""

    return {capability: get_presets(capability) for capability in CAPABILITIES}

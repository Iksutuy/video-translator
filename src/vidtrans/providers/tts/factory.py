"""Build TTS providers from saved settings and resolve their protocol."""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable, Mapping
from typing import Any

from vidtrans.domain.errors import ConfigError
from vidtrans.providers.tts.bailian import BailianTtsProvider
from vidtrans.providers.tts.base import TtsProvider
from vidtrans.providers.tts.openai_compat import OpenAiCompatibleTtsProvider
from vidtrans.providers.tts.volcengine import VolcengineTtsProvider

_PROVIDER_PROTOCOLS: dict[str, str] = {
    "openai": "openai",
    "bailian": "bailian",
    "volcengine": "volcengine",
}
_LABELS: dict[str, str] = {
    "openai": "云 TTS",
    "bailian": "百炼 TTS",
    "volcengine": "火山 TTS",
}
_REQUIRED_LABELS: dict[str, str] = {
    "api_key": "API Key（api_key）",
    "base_url": "服务地址（base_url）",
    "model": "模型（model）",
}
_WORKSPACE_PLACEHOLDER = re.compile(r"\{\s*workspace_?id\s*\}", re.IGNORECASE)
_ANY_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_OPENAI_CLIENT_TIMEOUT_S = 120


def _provider_id(config: Mapping[str, Any]) -> str:
    """Return the normalised ``provider_id``; legacy configs default to openai."""

    return str(config.get("provider_id") or "openai").strip().lower() or "openai"


def _protocol_from_preset(capability: str, provider_id: str, default: str) -> str:
    """Resolve the protocol from the preset registry when it is available."""

    try:
        presets = importlib.import_module("vidtrans.providers.presets")
        get_preset = getattr(presets, "get_preset", None)
        if not callable(get_preset):
            return default
        preset = get_preset(capability, provider_id)
    except Exception:  # noqa: BLE001 - registry absence or unknown id falls back
        return default
    raw = (
        preset.get("protocol") if isinstance(preset, Mapping) else getattr(preset, "protocol", None)
    )
    text = str(raw or "").strip().lower()
    if not text:
        return default
    if "bailian" in text or "dashscope" in text:
        return "bailian"
    if "volcengine" in text or "ark" in text or "doubao" in text:
        return "volcengine"
    if "openai" in text:
        return "openai"
    return default


def resolve_tts_protocol(config: Mapping[str, Any]) -> str:
    """Return the TTS protocol for ``config`` (``openai`` / ``bailian`` / ``volcengine``).

    Routing uses the saved ``provider_id`` and, when present, the protocol
    declared by the preset registry. Unknown or legacy ids fall back to the
    OpenAI-compatible protocol so existing settings keep working.
    """

    provider_id = _provider_id(config)
    default = _PROVIDER_PROTOCOLS.get(provider_id, "openai")
    return _protocol_from_preset("tts_cloud", provider_id, default)


def _required(config: Mapping[str, Any], key: str, label: str) -> str:
    """Return a required config string or raise a clear Chinese ConfigError."""

    value = str(config.get(key) or "").strip()
    if not value:
        raise ConfigError(f"{label} 缺少{_REQUIRED_LABELS[key]}")
    return value


def _resolved_base_url(config: Mapping[str, Any], *, protocol: str, label: str) -> str:
    """Return the base URL with Bailian workspace placeholders substituted."""

    base_url = _required(config, "base_url", label).rstrip("/")
    if protocol == "bailian":
        workspace_id = str(config.get("workspace_id") or "").strip()
        if _WORKSPACE_PLACEHOLDER.search(base_url):
            if not workspace_id:
                raise ConfigError(f"{label} 需要业务空间 ID（workspace_id），请在设置中填写")
            base_url = _WORKSPACE_PLACEHOLDER.sub(workspace_id, base_url)
        if _ANY_PLACEHOLDER.search(base_url):
            raise ConfigError(f"{label} 的 base_url 中仍有未替换的占位符，请填写 workspace_id")
    if not base_url.startswith(("http://", "https://")):
        raise ConfigError(f"{label} 的服务地址（base_url）必须以 http:// 或 https:// 开头")
    return base_url


def validate_tts_config(config: Mapping[str, Any]) -> None:
    """Validate required TTS settings and raise ``ConfigError`` when incomplete."""

    protocol = resolve_tts_protocol(config)
    label = _LABELS[protocol]
    _required(config, "api_key", label)
    _required(config, "model", label)
    _resolved_base_url(config, protocol=protocol, label=label)


def build_tts_provider(
    config: Mapping[str, Any],
    *,
    client_factory: Callable[..., Any] | None = None,
) -> TtsProvider:
    """Build the TTS provider selected by ``config['provider_id']``/protocol.

    OpenAI-compatible configs use ``client_factory`` (or a real OpenAI client);
    native Bailian/Volcengine adapters ignore ``client_factory`` and use httpx.
    """

    validate_tts_config(config)
    protocol = resolve_tts_protocol(config)
    label = _LABELS[protocol]
    api_key = _required(config, "api_key", label)
    model = _required(config, "model", label)
    base_url = _resolved_base_url(config, protocol=protocol, label=label)
    response_format = str(config.get("response_format") or "mp3")
    if protocol == "bailian":
        return BailianTtsProvider(
            api_key=api_key,
            base_url=base_url,
            model=model,
            response_format=response_format,
        )
    if protocol == "volcengine":
        return VolcengineTtsProvider(
            api_key=api_key,
            base_url=base_url,
            model=model,
            response_format=response_format,
        )
    if client_factory is not None:
        client = client_factory(
            api_key=api_key, base_url=base_url, timeout=_OPENAI_CLIENT_TIMEOUT_S
        )
    else:
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=base_url, timeout=_OPENAI_CLIENT_TIMEOUT_S)
    return OpenAiCompatibleTtsProvider(client=client, model=model, response_format=response_format)

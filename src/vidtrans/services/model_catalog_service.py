"""Resolve model/voice catalogs from remote OpenAI-compatible APIs or presets."""

from __future__ import annotations

from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

import httpx

from vidtrans.domain.errors import ValidationError
from vidtrans.logging import redact_text
from vidtrans.providers.presets import CAPABILITY_PRESETS, get_preset
from vidtrans.providers.upload.base import redact_secrets
from vidtrans.services.settings_service import SECRET_MASK, SettingsService

REMOTE_TIMEOUT_S = 10.0
_MAX_WARNING_CHARS = 300

_EVENT_RESOLVED = "settings.models.resolved"
_EVENT_FETCH_FAILED = "settings.models.fetch_failed"


def _log_event(event: str, *, level: str = "info", message: str = "", **fields: Any) -> None:
    """Emit one best-effort structured event; no-op until ``vidtrans.logging.log_event`` exists.

    Args and kwargs mirror ``log_event(event, *, level, message, **fields)``.
    Never raises, so catalog requests succeed even when logging is unconfigured.
    """

    try:
        import vidtrans.logging as logging_module

        log_event = getattr(logging_module, "log_event", None)
        if callable(log_event):
            log_event(event, level=level, message=message, **fields)
    except Exception:  # noqa: BLE001 - instrumentation must never break a request
        return


def _known_secrets(service: SettingsService, extra: tuple[str, ...]) -> list[str]:
    """Collect configured secret values plus request keys for redaction."""

    values: list[str] = []
    with suppress(Exception):  # partial services in tests or migrations
        values.extend(service.secret_values())
    for value in extra:
        cleaned = (value or "").strip()
        if cleaned and cleaned != SECRET_MASK:
            values.append(cleaned)
    return values


def _sanitize(text: str, secrets: list[str]) -> str:
    """Redact known secrets and URL credentials, flatten whitespace and cap length."""

    flattened = text.replace("\n", " ").strip()
    redacted = redact_text(redact_secrets(flattened, secrets), secrets)
    return redacted[:_MAX_WARNING_CHARS]


def _validate_base_url(value: str) -> str:
    """Validate an http(s) base URL without embedded credentials and return it trimmed.

    Args:
        value: Candidate base URL from the request or stored provider settings.
    Returns:
        The trimmed URL.
    Raises:
        ValidationError: When the URL is empty, not http(s), lacks a host or embeds
            credentials.
    """

    url = (value or "").strip()
    if not url:
        raise ValidationError("base_url 不能为空")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValidationError("base_url 不合法") from exc
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValidationError("base_url 必须是 http 或 https URL")
    if parts.username is not None or parts.password is not None:
        raise ValidationError("base_url 不能包含用户名或密码，请使用独立的 api_key 字段")
    return url


def _normalized_url(value: str) -> str:
    """Normalize a base URL for matching only, ignoring trailing slashes."""

    return value.strip().rstrip("/")


def _resolve_api_key(
    stored: dict[str, Any],
    *,
    provider_id: str,
    effective_base: str,
    requested_key: str | None,
) -> str:
    """Choose the API key for one catalog call without persisting or exposing it.

    A non-empty request key that is not the secret mask wins. Blank/masked keys
    fall back to the stored key only when the effective base URL has the same
    origin as the stored base URL, so changing the host can never send a stored
    credential to an unrelated endpoint.
    """

    key = (requested_key or "").strip()
    if key and key != SECRET_MASK:
        return key
    stored_key = str(stored.get("api_key") or "").strip()
    if not stored_key:
        return ""
    stored_base = str(stored.get("base_url") or "").strip()
    if stored_base and _same_origin(stored_base, effective_base):
        return stored_key
    return ""


def _same_origin(left: str, right: str) -> bool:
    """Return whether two absolute URLs share scheme, host and port."""

    try:
        a = urlsplit(left)
        b = urlsplit(right)
        return (
            a.scheme.lower() == b.scheme.lower()
            and (a.hostname or "").lower() == (b.hostname or "").lower()
            and a.port == b.port
        )
    except (TypeError, ValueError):
        return False

def _parse_remote_models(payload: Any) -> list[dict[str, str]]:
    """Extract ordered, deduplicated ``{id,label}`` entries from a ``/models`` payload.

    Supports OpenAI-style ``{"data": [...]}`` and generic ``{"models": [...]}``
    or bare-list responses; entries may be strings or dicts with ``id``/``model``/
    ``name`` and an optional ``label``/``display_name``/``name`` label.
    """

    raw_items: Any = None
    if isinstance(payload, dict):
        for key in ("data", "models"):
            candidate = payload.get(key)
            if isinstance(candidate, list) and candidate:
                raw_items = candidate
                break
        if raw_items is None:
            for key in ("data", "models"):
                candidate = payload.get(key)
                if isinstance(candidate, list):
                    raw_items = candidate
                    break
    elif isinstance(payload, list):
        raw_items = payload
    if not isinstance(raw_items, list):
        return []

    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_items:
        model_id = ""
        label = ""
        if isinstance(item, str):
            model_id = item.strip()
        elif isinstance(item, dict):
            raw_id = item.get("id") or item.get("model") or item.get("name")
            if isinstance(raw_id, str):
                model_id = raw_id.strip()
            raw_label = item.get("label") or item.get("display_name") or item.get("name")
            if isinstance(raw_label, str) and raw_label.strip() and raw_label.strip() != model_id:
                label = raw_label.strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "label": label or model_id})
    return models


def _fetch_remote_models(
    base_url: str,
    api_key: str,
    client: httpx.Client | None,
) -> list[dict[str, str]]:
    """Call ``GET {base_url}/models`` and parse the model list.

    Args:
        base_url: Validated provider base URL.
        api_key: Bearer token to send; omitted from headers when empty.
        client: Injected HTTP client (tests); a short-timeout client is created
            and closed when ``None``.
    Returns:
        Non-empty list of ``{id,label}`` models.
    Raises:
        Exception: Transport errors, non-2xx responses, invalid JSON or an empty
            model list propagate for the caller to fall back to presets.
    """

    url = f"{base_url.rstrip('/')}/models"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    owns_client = client is None
    http = client or httpx.Client(timeout=REMOTE_TIMEOUT_S)
    try:
        response = http.get(url, headers=headers)
        response.raise_for_status()
        payload = response.json()
    finally:
        if owns_client:
            http.close()
    models = _parse_remote_models(payload)
    if not models:
        raise ValueError("模型列表接口未返回可用模型")
    return models


def _with_request_model(
    models: list[dict[str, str]],
    model: str | None,
) -> list[dict[str, str]]:
    """Prepend a requested model id (``{id,label}``) when it is not already present."""

    requested = (model or "").strip()
    if not requested or any(item["id"] == requested for item in models):
        return list(models)
    return [{"id": requested, "label": requested}, *models]


def _preset_warning(preset: dict[str, Any], workspace_id: str) -> str:
    """Explain why a preset catalog was returned instead of a remote one."""

    if preset["protocol"] == "openai":
        return "OpenAI 兼容的语音接口不支持自动拉取模型列表，请手动填写模型 ID 或音色"
    warning = "该能力使用原生协议，不支持自动拉取模型列表，已使用预设配置"
    if "workspace_id" in preset.get("fields", []) and not workspace_id:
        warning += "；需要填写业务空间 ID（Workspace ID）"
    return warning


def _preset_result(
    preset: dict[str, Any],
    *,
    model: str | None,
    warning: str,
) -> dict[str, Any]:
    """Build a preset-sourced catalog response, optionally carrying a warning."""

    return {
        "models": _with_request_model(list(preset["models"]), model),
        "voices": list(preset["voices"]),
        "source": "preset",
        "warning": warning,
    }


def fetch_catalog(
    service: SettingsService,
    *,
    capability: str,
    provider_id: str,
    base_url: str | None = None,
    api_key: str | None = None,
    workspace_id: str | None = None,
    model: str | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Resolve model and voice candidates for one capability/provider preset.

    For ``llm`` with the OpenAI-compatible protocol this calls
    ``GET {base_url}/models`` using the request key or the stored key (only when
    the provider or base URL matches the stored configuration). Native speech
    protocols and failed remote calls fall back to the curated preset catalog.
    Nothing is persisted and ``api_key`` is never echoed. Returns a dict with
    ``models``, ``voices``, ``source`` and an optional ``warning``.

    Args:
        service: Settings service used to read stored config and secrets.
        capability: ``llm``, ``asr_cloud`` or ``tts_cloud``.
        provider_id: Preset id such as ``bailian``, ``volcengine``, ``deepseek``
            or ``openai``.
        base_url: Optional request override; falls back to the stored base URL.
        api_key: Optional request key; blank or masked keys may reuse the stored
            key under the matching rules above.
        workspace_id: Optional business workspace id used for warnings on native
            presets that require it.
        model: Optional current model id to keep in preset/fallback results.
        client: Optional injected httpx client (tests).
    Raises:
        ValidationError: Unknown capability/provider or missing/invalid base URL.
    """

    if capability not in CAPABILITY_PRESETS:
        raise ValidationError(f"不支持的 capability: {capability}")
    preset = get_preset(capability, provider_id)
    if preset is None:
        raise ValidationError(f"未知的 provider_id: {str(provider_id)[:64]}")

    stored = service.get_provider(capability)
    requested_base = (base_url or "").strip()
    stored_base = str(stored.get("base_url") or "").strip()
    effective_base = _validate_base_url(requested_base or stored_base)
    effective_workspace = (workspace_id or "").strip() or str(
        stored.get("workspace_id") or ""
    ).strip()
    effective_key = _resolve_api_key(
        stored,
        provider_id=provider_id,
        effective_base=effective_base,
        requested_key=api_key,
    )
    secrets = _known_secrets(service, (str(api_key or ""), effective_key))
    base_host = urlsplit(effective_base).hostname or ""

    if capability == "llm" and preset["protocol"] == "openai":
        try:
            remote_models = _fetch_remote_models(effective_base, effective_key, client)
        except Exception as exc:  # noqa: BLE001 - any remote failure falls back to presets
            reason = _sanitize(str(exc), secrets) or type(exc).__name__
            warning = _sanitize(f"获取远程模型列表失败，已使用预设列表: {reason}", secrets)
            _log_event(
                _EVENT_RESOLVED,
                capability=capability,
                provider_id=provider_id,
                source="preset",
                model_count=len(_with_request_model(list(preset["models"]), model)),
                voice_count=len(preset["voices"]),
            )
            _log_event(
                _EVENT_FETCH_FAILED,
                level="warning",
                message=warning,
                capability=capability,
                provider_id=provider_id,
                error_type=type(exc).__name__,
                host=base_host,
            )
            return _preset_result(preset, model=model, warning=warning)
        _log_event(
            _EVENT_RESOLVED,
            capability=capability,
            provider_id=provider_id,
            source="remote",
            model_count=len(remote_models),
            voice_count=0,
        )
        return {"models": remote_models, "voices": [], "source": "remote"}

    warning = _sanitize(_preset_warning(preset, effective_workspace), secrets)
    result = _preset_result(preset, model=model, warning=warning)
    _log_event(
        _EVENT_RESOLVED,
        capability=capability,
        provider_id=provider_id,
        source="preset",
        model_count=len(result["models"]),
        voice_count=len(result["voices"]),
    )
    return result

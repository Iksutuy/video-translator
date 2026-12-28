"""Resolve model/voice catalogs from remote OpenAI-compatible APIs or presets."""

from __future__ import annotations

import re
import time
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from vidtrans.domain.errors import ValidationError
from vidtrans.logging import redact_text
from vidtrans.providers.presets import CAPABILITY_PRESETS, get_preset
from vidtrans.providers.upload.base import redact_secrets
from vidtrans.services.settings_service import (
    PROVIDER_DEFAULTS,
    SECRET_MASK,
    SettingsService,
)

REMOTE_TIMEOUT_S = 10.0
_MAX_WARNING_CHARS = 300
_BAILIAN_PAGE_SIZE = 100
_BAILIAN_MAX_PAGES = 20
_BAILIAN_DEADLINE_S = 45.0
_BAILIAN_LIST_PATH = "/api/v1/models"
_BAILIAN_PROTOCOLS = frozenset({"bailian_asr", "bailian_tts"})
_WORKSPACE_PLACEHOLDER = re.compile(r"\{\s*workspace_?id\s*\}", re.IGNORECASE)
_ANY_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_ASR_MODEL_MARKERS = frozenset(
    {
        "asr",
        "stt",
        "transcription",
        "transcribe",
        "recognition",
        "paraformer",
        "sensevoice",
        "whisper",
    }
)
_TTS_MODEL_MARKERS = frozenset({"tts", "synthesis", "synthesize", "cosyvoice", "sambert"})
_NON_SPEECH_MARKERS = frozenset(
    {
        "llm",
        "chat",
        "completion",
        "embedding",
        "embed",
        "rerank",
        "vision",
        "image",
        "video",
        "omni",
        "multimodal",
    }
)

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


def _is_default_provider_base(
    capability: str,
    stored_base: str,
    stored_provider: str,
    provider_id: str,
) -> bool:
    """Return whether the stored base is the generic default for the same provider."""

    default_base = str(PROVIDER_DEFAULTS.get(capability, {}).get("base_url") or "")
    return (
        bool(default_base)
        and stored_provider == provider_id
        and _normalized_url(stored_base) == _normalized_url(default_base)
    )


def _has_workspace_placeholder(value: str) -> bool:
    """Return whether ``value`` contains a ``{WorkspaceId}``-style placeholder."""

    return bool(_WORKSPACE_PLACEHOLDER.search(value))


def _valid_workspace_id(value: str) -> bool:
    """Return whether a workspace id is a safe single DNS label."""

    return bool(_DNS_LABEL.fullmatch(value))


def _valid_hostname(hostname: str) -> bool:
    """Return whether ``hostname`` is a syntactically valid DNS name."""

    host = hostname.rstrip(".")
    if not host or len(host) > 253:
        return False
    return all(_DNS_LABEL.fullmatch(label) for label in host.split("."))


def _workspace_comparable_url(base_url: str, workspace_id: str) -> str:
    """Resolve workspace placeholders only for same-origin key-reuse checks."""

    base = base_url.strip()
    if not _has_workspace_placeholder(base):
        return base
    if not _valid_workspace_id(workspace_id):
        return ""
    return _WORKSPACE_PLACEHOLDER.sub(workspace_id, base)


def _resolved_workspace_base(base_url: str, workspace_id: str) -> str:
    """Substitute ``{WorkspaceId}`` and validate the final Bailian base URL.

    Args:
        base_url: Original base URL, possibly containing a workspace placeholder.
        workspace_id: Workspace id used for the substitution.
    Returns:
        The workspace-scoped base URL without trailing whitespace.
    Raises:
        ValueError: When the workspace id is invalid, placeholders remain or the
            final host is not a valid hostname.
    """

    if not _valid_workspace_id(workspace_id):
        raise ValueError("workspace id 不合法")
    template = base_url.strip()
    resolved = _WORKSPACE_PLACEHOLDER.sub(workspace_id, template)
    if _ANY_PLACEHOLDER.search(resolved):
        raise ValueError("base_url 仍包含未替换的占位符")
    try:
        validated = _validate_base_url(resolved)
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc
    host = urlsplit(validated).hostname or ""
    template_host = urlsplit(template).hostname or ""
    if not _valid_hostname(host) or (_has_workspace_placeholder(template_host) and "." not in host):
        raise ValueError("base_url 的最终主机名不合法")
    return validated


def _resolve_api_key(
    stored: dict[str, Any],
    *,
    provider_id: str,
    effective_base: str,
    requested_key: str | None,
    workspace_id: str = "",
    stored_workspace_id: str = "",
) -> str:
    """Choose the API key for one catalog call without persisting or exposing it.

    A non-empty request key that is not the secret mask wins. Blank/masked keys
    fall back to the stored key only when the effective base URL has the same
    origin as the stored base URL, so changing the host can never send a stored
    credential to an unrelated endpoint. Workspace placeholders are compared
    using the workspace ids that would be substituted for each base, so a key
    stored with a templated ``{WorkspaceId}`` base stays reusable when the
    request supplies the resolved host (and vice versa) without weakening the
    host check.
    """

    key = (requested_key or "").strip()
    if key and key != SECRET_MASK:
        return key
    stored_key = str(stored.get("api_key") or "").strip()
    if not stored_key:
        return ""
    stored_base = str(stored.get("base_url") or "").strip()
    if not stored_base:
        return ""
    if not (_has_workspace_placeholder(stored_base) or _has_workspace_placeholder(effective_base)):
        if _same_origin(stored_base, effective_base):
            return stored_key
        return ""
    stored_compare = _workspace_comparable_url(stored_base, stored_workspace_id or workspace_id)
    effective_compare = _workspace_comparable_url(
        effective_base, workspace_id or stored_workspace_id
    )
    if stored_compare and effective_compare:
        if _same_origin(stored_compare, effective_compare):
            return stored_key
        return ""
    if _same_origin(stored_base, effective_base):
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


def _bailian_models_url(base_url: str, page_no: int) -> str:
    """Build one Bailian model-list page URL, normalizing slashes and path.

    Args:
        base_url: Workspace-scoped base URL (may include a proxy path prefix).
        page_no: One-based page number.
    Returns:
        Absolute URL with ``page_no``/``page_size`` query parameters.
    """

    parts = urlsplit(base_url.strip())
    path = parts.path.rstrip("/")
    if path.endswith(_BAILIAN_LIST_PATH):
        endpoint_path = path
    elif path.endswith("/api/v1"):
        endpoint_path = f"{path}/models"
    else:
        endpoint_path = f"{path}{_BAILIAN_LIST_PATH}"
    query = f"page_no={page_no}&page_size={_BAILIAN_PAGE_SIZE}"
    return urlunsplit((parts.scheme, parts.netloc, endpoint_path, query, ""))


def _token_set(value: Any) -> frozenset[str]:
    """Normalize modalities, capabilities or names into lowercase word tokens."""

    if isinstance(value, str):
        return frozenset(re.findall(r"[a-z0-9]+", value.lower()))
    if isinstance(value, (list, tuple, set, frozenset)):
        tokens: set[str] = set()
        for entry in value:
            tokens.update(_token_set(entry))
        return frozenset(tokens)
    if isinstance(value, dict):
        tokens = set()
        for key, flag in value.items():
            if flag:
                tokens.update(_token_set(str(key)))
                if isinstance(flag, str):
                    tokens.update(_token_set(flag))
        return frozenset(tokens)
    return frozenset()


def _non_negative_int(value: Any) -> int | None:
    """Parse an API total count, returning ``None`` for missing/invalid values."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _parse_bailian_page(payload: Any) -> tuple[list[Any], int | None]:
    """Extract ``output.models`` and the optional total from one page payload.

    Raises:
        ValueError: When the response is not a Bailian model-list envelope.
    """

    if not isinstance(payload, dict):
        raise ValueError("百炼模型列表接口返回格式异常")
    output = payload.get("output")
    if not isinstance(output, dict) or not isinstance(output.get("models"), list):
        raise ValueError("百炼模型列表接口返回格式异常")
    total = _non_negative_int(output.get("total"))
    if total is None:
        total = _non_negative_int(payload.get("total"))
    return output["models"], total


def _parse_bailian_models(raw_items: list[Any]) -> list[dict[str, Any]]:
    """Normalize raw Bailian entries (``model``, ``name``, modalities, capabilities)."""

    models: list[dict[str, Any]] = []
    for item in raw_items:
        model_id = ""
        label = ""
        metadata: dict[str, Any] = {}
        capabilities: Any = None
        if isinstance(item, str):
            model_id = item.strip()
        elif isinstance(item, dict):
            raw_id = item.get("model") or item.get("id")
            if isinstance(raw_id, str):
                model_id = raw_id.strip()
            raw_label = item.get("name") or item.get("label")
            if isinstance(raw_label, str) and raw_label.strip():
                label = raw_label.strip()
            raw_meta = item.get("inference_metadata")
            if isinstance(raw_meta, dict):
                metadata = raw_meta
            capabilities = item.get("capabilities")
        if not model_id:
            continue
        model_capabilities = _token_set(capabilities)
        if "capabilities" in metadata:
            model_capabilities = model_capabilities | _token_set(metadata.get("capabilities"))
        models.append(
            {
                "id": model_id,
                "label": label or model_id,
                "request_modalities": _token_set(metadata.get("request_modality")),
                "response_modalities": _token_set(metadata.get("response_modality")),
                "capabilities": model_capabilities,
                "name_tokens": _token_set(f"{model_id} {label}"),
            }
        )
    return models


def _modality_match(model: dict[str, Any], capability: str) -> bool | None:
    """Return whether complete directional modalities match, or ``None`` if absent."""

    request_modalities = model["request_modalities"]
    response_modalities = model["response_modalities"]
    if not request_modalities or not response_modalities:
        return None
    if capability == "asr_cloud":
        return "audio" in request_modalities and "text" in response_modalities
    return "text" in request_modalities and "audio" in response_modalities


def _capability_fallback(model: dict[str, Any], capability: str) -> bool:
    """Conservatively match missing-modality models by capabilities or name markers.

    Design decision: complete ``request_modality``/``response_modality`` metadata
    is authoritative for direction. When either side is missing or ambiguous, the
    fallback accepts only explicit ASR/TTS capability markers, known model-family
    names, or (for ASR only) an ``audio`` token without any TTS/LLM marker; bare
    ``audio`` is never enough for TTS. Models whose capabilities explicitly name
    another capability are excluded before checking their name.
    """

    capabilities: frozenset[str] = model["capabilities"]
    name_tokens: frozenset[str] = model["name_tokens"]
    if capability == "asr_cloud":
        target, other = _ASR_MODEL_MARKERS, _TTS_MODEL_MARKERS
    else:
        target, other = _TTS_MODEL_MARKERS, _ASR_MODEL_MARKERS
    if capabilities:
        if capabilities & target:
            return True
        if capabilities & (other | _NON_SPEECH_MARKERS):
            return False
    if name_tokens & target:
        return True
    if name_tokens & (other | _NON_SPEECH_MARKERS):
        return False
    return capability == "asr_cloud" and "audio" in name_tokens and "speech" not in name_tokens


def _filter_bailian_models(
    models: list[dict[str, Any]],
    capability: str,
) -> list[dict[str, str]]:
    """Filter remote models for ASR/TTS and return ``{id,label}`` entries."""

    selected: list[dict[str, str]] = []
    for model in models:
        matched = _modality_match(model, capability)
        if matched is True or (matched is None and _capability_fallback(model, capability)):
            selected.append({"id": model["id"], "label": model["label"]})
    return selected


def _monotonic() -> float:
    """Monotonic clock used for the overall Bailian pagination deadline."""

    return time.monotonic()


def _fetch_bailian_models(
    base_url: str,
    api_key: str,
    client: httpx.Client | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch every page of Bailian native model metadata.

    Calls ``GET {base_url}/api/v1/models?page_no=N&page_size=100`` with a Bearer
    token. When the response reports a total, pagination continues until that
    many unique models are collected or an empty page arrives (short pages are
    not treated as the end because servers may cap the effective page size).
    Without a total, a short/empty page ends pagination. An overall deadline
    (``_BAILIAN_DEADLINE_S``) and ``_BAILIAN_MAX_PAGES`` cap runaway paging.
    Entries are parsed and deduplicated by model id while preserving first-seen
    order.

    Args:
        base_url: Workspace-scoped base URL (placeholders already substituted).
        api_key: Bearer token sent to the workspace endpoint.
        client: Injected HTTP client (tests); an owned short-timeout client is
            created and closed when ``None``.
    Returns:
        ``(models, truncation_reason)`` where ``truncation_reason`` is ``None``
        for a complete scan, or one of ``"deadline"``, ``"max_pages"`` or
        ``"incomplete"`` when results may be truncated and must be surfaced.
    Raises:
        Exception: Transport errors, non-2xx responses, invalid JSON or an
            unexpected envelope propagate for the caller to fall back to presets.
    """

    headers = {"Accept": "application/json", "Authorization": f"Bearer {api_key}"}
    owns_client = client is None
    http = client or httpx.Client(timeout=REMOTE_TIMEOUT_S)
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    total: int | None = None
    truncation: str | None = None
    deadline = _monotonic() + _BAILIAN_DEADLINE_S
    try:
        for page_no in range(1, _BAILIAN_MAX_PAGES + 1):
            if _monotonic() >= deadline:
                truncation = "deadline"
                break
            response = http.get(_bailian_models_url(base_url, page_no), headers=headers)
            response.raise_for_status()
            raw_items, page_total = _parse_bailian_page(response.json())
            if page_total is not None:
                total = page_total
            if not raw_items:
                if total is not None and len(collected) < total:
                    truncation = "incomplete"
                break
            for model in _parse_bailian_models(raw_items):
                if model["id"] in seen_ids:
                    continue
                seen_ids.add(model["id"])
                collected.append(model)
            if total is not None:
                if len(collected) >= total:
                    break
                # Keep paging on short pages: the server may cap page_size
                # below what we requested while total still reports more models.
            elif len(raw_items) < _BAILIAN_PAGE_SIZE:
                break
        else:
            truncation = "max_pages"
    finally:
        if owns_client:
            http.close()
    return collected, truncation


def _bailian_truncation_warning(reason: str, count: int) -> str:
    """Describe why a paginated Bailian model result may be incomplete."""

    if reason == "deadline":
        return (
            f"百炼模型列表结果不完整：已超过总时限（{_BAILIAN_DEADLINE_S:g} 秒），"
            f"仅获取到 {count} 个模型"
        )
    if reason == "max_pages":
        return (
            f"百炼模型列表结果不完整：已达到分页上限（{_BAILIAN_MAX_PAGES} 页），"
            f"仅获取到 {count} 个模型"
        )
    return f"百炼模型列表结果不完整：接口未返回全部模型，仅获取到 {count} 个模型"


def _bailian_fallback(
    preset: dict[str, Any],
    *,
    capability: str,
    provider_id: str,
    model: str | None,
    warning: str,
    secrets: list[str],
    error_type: str | None = None,
    host: str = "",
) -> dict[str, Any]:
    """Return the preset catalog with a sanitized warning and structured events."""

    clean_warning = _sanitize(warning, secrets)
    result = _preset_result(preset, model=model, warning=clean_warning)
    _log_event(
        _EVENT_RESOLVED,
        capability=capability,
        provider_id=provider_id,
        source="preset",
        model_count=len(result["models"]),
        voice_count=len(result["voices"]),
    )
    if error_type is not None:
        _log_event(
            _EVENT_FETCH_FAILED,
            level="warning",
            message=clean_warning,
            capability=capability,
            provider_id=provider_id,
            error_type=error_type,
            host=host,
        )
    return result


def _resolve_bailian_catalog(
    preset: dict[str, Any],
    *,
    capability: str,
    provider_id: str,
    base_url: str,
    workspace_id: str,
    api_key: str,
    model: str | None,
    client: httpx.Client | None,
    secrets: list[str],
    stored_key_blocked: bool = False,
) -> dict[str, Any]:
    """Discover Bailian native ASR/TTS models, falling back to the preset catalog.

    The caller resolves the reusable API key from the original base URL before
    this function substitutes the ``{WorkspaceId}`` placeholder. Missing/invalid
    configuration skips the network and returns the preset with an actionable
    warning; remote errors, empty responses and zero matching models fall back
    the same way with a distinct warning. When a stored key exists but the host
    or workspace changed (so the stored key is intentionally not reused), the
    warning asks the user to re-enter the API key instead of claiming none is
    configured. Pagination truncation due to deadline/page cap is surfaced as a
    warning on partial remote results instead of silently dropping models. TTS
    voices always come from the preset because the model-list API does not
    return voices.
    """

    if not workspace_id:
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning="需要填写业务空间 ID（Workspace ID）后才能自动获取百炼模型列表，已使用预设配置",
            secrets=secrets,
        )
    if not _valid_workspace_id(workspace_id):
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning="业务空间 ID（Workspace ID）格式不合法，无法自动获取百炼模型列表，已使用预设配置",
            secrets=secrets,
        )
    if not api_key:
        warning = (
            "服务地址或工作空间已变更，已保存的 API Key 不会跨地址复用，"
            "请重新输入 API Key 后重试，已使用预设配置"
            if stored_key_blocked
            else "缺少 API Key（api_key），无法自动获取百炼模型列表，已使用预设配置"
        )
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning=warning,
            secrets=secrets,
        )
    try:
        resolved_base = _resolved_workspace_base(base_url, workspace_id)
    except ValueError as exc:
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning=f"百炼服务地址（base_url）无效，无法自动获取模型列表，已使用预设配置: {exc}",
            secrets=secrets,
        )
    host = urlsplit(resolved_base).hostname or ""
    try:
        remote_models, truncation = _fetch_bailian_models(resolved_base, api_key, client)
    except Exception as exc:  # noqa: BLE001 - any remote failure falls back to presets
        reason = _sanitize(str(exc), secrets) or type(exc).__name__
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning=f"获取百炼模型列表失败，已使用预设列表: {reason}",
            secrets=secrets,
            error_type=type(exc).__name__,
            host=host,
        )
    if not remote_models:
        warning = (
            f"{_bailian_truncation_warning(truncation, 0)}，已使用预设列表"
            if truncation is not None
            else "百炼模型列表接口未返回任何模型，已使用预设列表"
        )
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning=warning,
            secrets=secrets,
            error_type="TruncatedRemoteModels" if truncation is not None else "EmptyRemoteModels",
            host=host,
        )
    filtered = _filter_bailian_models(remote_models, capability)
    if not filtered:
        label = "ASR" if capability == "asr_cloud" else "TTS"
        warning = f"百炼模型列表中没有适用于 {label} 的模型，已使用预设列表"
        if truncation is not None:
            warning = f"{_bailian_truncation_warning(truncation, len(remote_models))}；{warning}"
        return _bailian_fallback(
            preset,
            capability=capability,
            provider_id=provider_id,
            model=model,
            warning=warning,
            secrets=secrets,
            error_type="NoMatchingModels",
            host=host,
        )
    result_models = _with_request_model(filtered, model)
    voices = list(preset["voices"])
    result: dict[str, Any] = {"models": result_models, "voices": voices, "source": "remote"}
    warnings: list[str] = []
    if truncation is not None:
        warnings.append(_bailian_truncation_warning(truncation, len(remote_models)))
    if capability == "tts_cloud":
        warnings.append("模型列表已从百炼远程接口获取；音色仍使用预设配置（接口不返回音色）")
    if warnings:
        result["warning"] = _sanitize("；".join(warnings), secrets)
    _log_event(
        _EVENT_RESOLVED,
        capability=capability,
        provider_id=provider_id,
        source="remote",
        model_count=len(result_models),
        voice_count=len(voices),
    )
    return result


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
    the provider or base URL matches the stored configuration). For Bailian
    native speech protocols (``bailian_asr``/``bailian_tts``) it resolves the
    reusable key first, substitutes ``{WorkspaceId}`` in the base URL, and pages
    through ``GET {workspace_base}/api/v1/models``; TTS voices stay preset-backed.
    Other native speech protocols and failed remote calls fall back to the
    curated preset catalog with an actionable warning. Nothing is persisted and
    ``api_key`` is never echoed. Returns a dict with ``models``, ``voices``,
    ``source`` and an optional ``warning``.

    Args:
        service: Settings service used to read stored config and secrets.
        capability: ``llm``, ``asr_cloud`` or ``tts_cloud``.
        provider_id: Preset id such as ``bailian``, ``volcengine``, ``deepseek``
            or ``openai``.
        base_url: Optional request override; falls back to the stored base URL
            (or the preset base URL for Bailian native discovery when the stored
            base belongs to another provider).
        api_key: Optional request key; blank or masked keys may reuse the stored
            key under the matching rules above.
        workspace_id: Optional business workspace id; falls back to the stored
            one and is required for Bailian native remote discovery.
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
    stored_provider = str(stored.get("provider_id") or "").strip()
    native_bailian = (
        capability in {"asr_cloud", "tts_cloud"} and preset["protocol"] in _BAILIAN_PROTOCOLS
    )
    candidate_base = requested_base or stored_base
    base_from_preset = False
    stored_default_base = _is_default_provider_base(
        capability, stored_base, stored_provider, provider_id
    )
    stored_base_is_generic = not stored_base or stored_default_base
    if (
        native_bailian
        and not requested_base
        and (stored_base_is_generic or stored_provider != provider_id)
    ):
        # A fresh/other-provider/generic-default stored base is not a workspace
        # endpoint; use the preset's workspace template for Bailian native discovery.
        candidate_base = str(preset.get("base_url") or "")
        base_from_preset = True
    effective_base = _validate_base_url(candidate_base)
    effective_workspace = (workspace_id or "").strip() or str(
        stored.get("workspace_id") or ""
    ).strip()
    stored_workspace = str(stored.get("workspace_id") or "").strip()
    key_stored = stored
    if base_from_preset and stored_provider == provider_id and stored_base_is_generic:
        # The stored base was only the generic/empty default; compare the stored
        # key against the selected preset template so it can be reused safely.
        key_stored = {**stored, "base_url": str(preset.get("base_url") or "")}
    effective_key = _resolve_api_key(
        key_stored,
        provider_id=provider_id,
        effective_base=effective_base,
        requested_key=api_key,
        workspace_id=effective_workspace,
        stored_workspace_id=stored_workspace,
    )
    stored_key_blocked = bool(str(key_stored.get("api_key") or "").strip()) and not effective_key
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

    if native_bailian:
        return _resolve_bailian_catalog(
            preset,
            capability=capability,
            provider_id=provider_id,
            base_url=effective_base,
            workspace_id=effective_workspace,
            api_key=effective_key,
            model=model,
            client=client,
            secrets=secrets,
            stored_key_blocked=stored_key_blocked,
        )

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

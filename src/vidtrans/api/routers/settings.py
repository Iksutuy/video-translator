"""Settings, cookie upload and provider test endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Request, UploadFile
from pydantic import BaseModel, Field

from vidtrans.api.schemas import ProviderTestRequest, SettingsUpdateRequest
from vidtrans.api.security import check_same_origin, require_auth
from vidtrans.domain.errors import ValidationError
from vidtrans.providers.presets import presets_payload
from vidtrans.services.model_catalog_service import fetch_catalog
from vidtrans.services.provider_test_service import test_provider
from vidtrans.services.settings_service import COOKIE_SITES

router = APIRouter(prefix="/api/v1/settings", dependencies=[Depends(require_auth)])
_MAX_COOKIE_BYTES = 1024 * 1024


class ModelCatalogRequest(BaseModel):
    """Resolve model/voice candidates for one provider capability/preset."""

    capability: str = Field(min_length=1, max_length=32)
    provider_id: str = Field(min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=4096)
    workspace_id: str | None = Field(default=None, max_length=256)
    model: str | None = Field(default=None, max_length=256)


def _log_event(event: str, **fields: Any) -> None:
    """Emit one best-effort structured event; no-op until ``vidtrans.logging.log_event`` exists."""

    try:
        import vidtrans.logging as logging_module

        log_event = getattr(logging_module, "log_event", None)
        if callable(log_event):
            log_event(event, **fields)
    except Exception:  # noqa: BLE001 - instrumentation must never break settings routes
        return


def _payload(request: Request) -> dict[str, Any]:
    service = request.app.state.settings_service
    settings = request.app.state.settings
    data = service.public_settings()
    data["limits"] = {
        "max_duration_s": settings.max_duration_s,
        "max_upload_bytes": settings.max_upload_bytes,
        "max_tts_duration_s": settings.max_tts_duration_s,
    }
    return data


@router.get("")
def get_settings(request: Request) -> dict[str, Any]:
    """Return masked provider config and cookie configuration status."""

    return _payload(request)


@router.put("")
def update_settings(payload: SettingsUpdateRequest, request: Request) -> dict[str, Any]:
    """Update one or more provider configs; blank/masked secrets are preserved."""

    check_same_origin(request)
    service = request.app.state.settings_service
    for name, config in payload.providers.items():
        try:
            service.set_provider(name, config)
        except KeyError as exc:
            raise ValidationError(f"未知的 provider: {name}") from exc
        _log_event("settings.provider.updated", provider=name)
    try:
        from vidtrans.logging import set_redaction_secrets

        set_redaction_secrets(service.secret_values())
    except Exception:  # noqa: BLE001 - redaction refresh must never fail a save
        pass
    return _payload(request)


@router.get("/presets")
def get_presets() -> dict[str, Any]:
    """Return provider presets grouped by capability (LLM, cloud ASR, cloud TTS)."""

    return presets_payload()


@router.post("/models")
def fetch_models(payload: ModelCatalogRequest, request: Request) -> dict[str, Any]:
    """Resolve models/voices from a remote ``/models`` API or preset fallback."""

    check_same_origin(request)
    catalog_client = getattr(request.app.state, "model_catalog_client", None)
    return fetch_catalog(
        request.app.state.settings_service,
        capability=payload.capability,
        provider_id=payload.provider_id,
        base_url=payload.base_url,
        api_key=payload.api_key,
        workspace_id=payload.workspace_id,
        model=payload.model,
        client=catalog_client,
    )


@router.put("/cookies/{site}")
async def upload_cookie(
    site: str,
    request: Request,
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    """Validate and store a Netscape-format cookie file for YouTube/Bilibili."""

    check_same_origin(request)
    if site not in COOKIE_SITES:
        raise ValidationError("不支持的站点")
    raw = await file.read(_MAX_COOKIE_BYTES + 1)
    if len(raw) > _MAX_COOKIE_BYTES:
        raise ValidationError("Cookie 文件超过 1MB 限制")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError("Cookie 文件必须是 UTF-8 文本") from exc
    if not text.strip():
        raise ValidationError("Cookie 文件为空")
    first_line = text.lstrip().splitlines()[0] if text.strip() else ""
    if "Netscape HTTP Cookie File" not in first_line and "\t" not in text:
        raise ValidationError("请上传 Netscape 格式的 cookies.txt 文件")
    request.app.state.settings_service.set_cookie_text(site, text)
    return {"ok": True, "site": site, "configured": True}


@router.delete("/cookies/{site}")
def delete_cookie(site: str, request: Request) -> dict[str, Any]:
    """Remove a stored cookie file."""

    check_same_origin(request)
    if site not in COOKIE_SITES:
        raise ValidationError("不支持的站点")
    request.app.state.settings_service.clear_cookie(site)
    return {"ok": True, "site": site, "configured": False}


@router.post("/test")
def test(request: Request, payload: ProviderTestRequest) -> dict[str, Any]:
    """Test one configured provider and return a sanitized result."""

    check_same_origin(request)
    factory = getattr(request.app.state, "client_factory", None)
    result = test_provider(
        request.app.state.settings,
        request.app.state.settings_service,
        payload.provider,
        client_factory=factory,
    )
    return result

"""Runtime environment status, preflight and tool/model management endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from vidtrans.api.security import check_same_origin, require_auth
from vidtrans.domain.errors import ValidationError
from vidtrans.runtime.installer import (
    activate_tool,
    delete_tool_version,
    install_tool,
    rollback_tool,
)
from vidtrans.runtime.models import delete_model, download_model
from vidtrans.runtime.status import build_environment_status

router = APIRouter(prefix="/api/v1/environment")


class ToolVersionRequest(BaseModel):
    """Request body for tool install/activate operations."""

    version: str | None = Field(default=None, max_length=64)


def _log_event(event: str, **fields: Any) -> None:
    """Emit one best-effort structured event; never break environment routes."""

    try:
        from vidtrans.logging import log_event

        log_event(event, **fields)
    except Exception:  # noqa: BLE001 - instrumentation must never break routes
        return


def _status(request: Request) -> dict[str, Any]:
    """Build the current environment status for the request's settings."""

    return build_environment_status(request.app.state.settings)


@router.get("/preflight", dependencies=[Depends(require_auth)])
def preflight(request: Request) -> dict[str, Any]:
    """Authenticated startup preflight report (same structure as environment status).

    The payload includes local paths and triggers tool probes, so it must not be
    exposed to unauthenticated clients even when the server listens on a LAN.
    """

    return _status(request)


@router.get("", dependencies=[Depends(require_auth)])
def get_environment(request: Request) -> dict[str, Any]:
    """Return environment checks, tool versions and local model status."""

    return _status(request)


@router.post("/tools/{tool}/install", dependencies=[Depends(require_auth)])
def install_environment_tool(
    tool: str,
    request: Request,
    payload: ToolVersionRequest | None = None,
) -> dict[str, Any]:
    """Download, verify and install a managed tool version.

    An empty/omitted version installs the catalog's latest compatible release.
    Installation does not activate the version.
    """

    check_same_origin(request)
    settings = request.app.state.settings
    version = payload.version if payload is not None else None
    installed = install_tool(settings, tool, version)
    _log_event(
        "environment.tool.install",
        message=f"installed {tool} {installed}",
        tool=tool,
        version=installed,
    )
    return _status(request)


@router.post("/tools/{tool}/activate", dependencies=[Depends(require_auth)])
def activate_environment_tool(
    tool: str,
    payload: ToolVersionRequest,
    request: Request,
) -> dict[str, Any]:
    """Activate an installed tool version (records the previous version)."""

    check_same_origin(request)
    if not payload.version:
        raise ValidationError("缺少版本号")
    settings = request.app.state.settings
    version = activate_tool(settings, tool, payload.version)
    _log_event(
        "environment.tool.activate",
        message=f"activated {tool} {version}",
        tool=tool,
        version=version,
    )
    return _status(request)


@router.post("/tools/{tool}/rollback", dependencies=[Depends(require_auth)])
def rollback_environment_tool(tool: str, request: Request) -> dict[str, Any]:
    """Roll back a tool to its previous active version."""

    check_same_origin(request)
    settings = request.app.state.settings
    version = rollback_tool(settings, tool)
    _log_event(
        "environment.tool.rollback",
        message=f"rolled back {tool} to {version}",
        tool=tool,
        version=version,
    )
    return _status(request)


@router.delete(
    "/tools/{tool}/versions/{version}", dependencies=[Depends(require_auth)]
)
def delete_environment_tool_version(
    tool: str, version: str, request: Request
) -> dict[str, Any]:
    """Delete an installed tool version (the active version is rejected)."""

    check_same_origin(request)
    settings = request.app.state.settings
    delete_tool_version(settings, tool, version)
    _log_event(
        "environment.tool.delete",
        message=f"deleted {tool} {version}",
        tool=tool,
        version=version,
    )
    return _status(request)


@router.post("/models/{name}/download", dependencies=[Depends(require_auth)])
def download_environment_model(name: str, request: Request) -> dict[str, Any]:
    """Download a pinned local ASR model snapshot."""

    check_same_origin(request)
    settings = request.app.state.settings
    path = download_model(settings, name)
    _log_event(
        "environment.model.download",
        message=f"downloaded model {name}",
        model=name,
        path=str(path),
    )
    return _status(request)


@router.delete("/models/{name}", dependencies=[Depends(require_auth)])
def delete_environment_model(name: str, request: Request) -> dict[str, Any]:
    """Delete a downloaded local ASR model."""

    check_same_origin(request)
    settings = request.app.state.settings
    delete_model(settings, name)
    _log_event(
        "environment.model.delete",
        message=f"deleted model {name}",
        model=name,
    )
    return _status(request)

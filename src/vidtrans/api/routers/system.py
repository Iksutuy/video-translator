"""Health, auth, options and parse endpoints."""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from vidtrans.api.deps import options_response, probe_video, public_parse
from vidtrans.api.schemas import LoginRequest, ParseRequest
from vidtrans.api.security import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    _trusted_proxy_auth,
    auth_enabled,
    auth_required,
    check_same_origin,
    make_session,
    proxy_auth_required,
    require_auth,
    session_valid,
    verify_password,
)
from vidtrans.domain.errors import VidtransError

router = APIRouter(prefix="/api/v1")
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


def _client_key(request: Request) -> str:
    """Return a rate-limit key; only trust XFF from a loopback proxy."""

    host = request.client.host if request.client else "unknown"
    if host in {"127.0.0.1", "::1"}:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            if candidate:
                return candidate
    return host


def _prune_failures(now: float) -> None:
    """Drop expired buckets and enforce a hard upper bound."""

    for key in list(_failures):
        entries = [stamp for stamp in _failures[key] if now - stamp < 60]
        if entries:
            _failures[key] = entries
        else:
            del _failures[key]
    while len(_failures) > 1024:
        _failures.pop(next(iter(_failures)))


def _check_login_rate(request: Request) -> None:
    key = _client_key(request)
    now = time.monotonic()
    with _failures_lock:
        entries = [stamp for stamp in _failures.get(key, []) if now - stamp < 60]
        _failures[key] = entries
        if len(_failures) > 1024:
            _prune_failures(now)
            entries = _failures.get(key, [])
        if len(entries) >= 8:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"code": "rate_limited", "message": "登录尝试过于频繁，请稍后再试"},
            )


def _record_failure(request: Request) -> None:
    key = _client_key(request)
    now = time.monotonic()
    with _failures_lock:
        if len(_failures) > 1024:
            _prune_failures(now)
        _failures.setdefault(key, []).append(now)


class HealthResponse(BaseModel):
    status: str
    version: str


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Public liveness endpoint."""

    from vidtrans import __version__

    return HealthResponse(status="ok", version=__version__)


@router.get("/auth/status")
def auth_status(request: Request) -> dict[str, Any]:
    """Public auth state for the login screen."""

    settings = request.app.state.settings
    required = auth_required(settings)
    authenticated = (
        not required
        or _trusted_proxy_auth(request)
        or session_valid(settings, request.cookies.get(SESSION_COOKIE))
    )
    return {"auth_enabled": required, "authenticated": authenticated}


@router.post("/auth/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    """Verify the password and set an HttpOnly signed session cookie."""

    check_same_origin(request)
    _check_login_rate(request)
    settings = request.app.state.settings
    if not auth_enabled(settings):
        if proxy_auth_required(settings):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "proxy_auth_required", "message": "当前由反向代理认证，请通过代理访问"},
            )
        return {"ok": True}
    if not verify_password(settings, payload.password):
        _record_failure(request)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "invalid_password", "message": "密码错误"},
        )
    response.set_cookie(
        key=SESSION_COOKIE,
        value=make_session(settings),
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    return {"ok": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    """Clear the session cookie (same-origin only)."""

    check_same_origin(request)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/options", dependencies=[Depends(require_auth)])
def options(request: Request) -> dict[str, Any]:
    """Return the complete options/capabilities contract for the UI."""

    return options_response(request.app)


@router.post("/parse", dependencies=[Depends(require_auth)])
def parse(payload: ParseRequest, request: Request) -> dict[str, Any]:
    """Resolve one source URL and return metadata/caption availability."""

    check_same_origin(request)
    try:
        info = probe_video(request.app, payload.url)
    except VidtransError:
        raise
    return public_parse(request.app, info)

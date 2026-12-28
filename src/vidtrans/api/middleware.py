"""ASGI middleware that logs every HTTP request with a request id."""

from __future__ import annotations

import re
import time
import traceback
import uuid
from typing import Any

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from vidtrans.logging import log_event, reset_request_id, set_request_id

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_INTERNAL_ERROR_MESSAGE = "Internal Server Error"


def _safe_log_event(event: str, **fields: Any) -> None:
    """Emit a log event while guaranteeing logging can never fail a request."""

    try:
        log_event(event, **fields)
    except Exception:  # noqa: BLE001 - request handling must survive logger failures
        return None


def _request_id(scope: Scope) -> str:
    """Return a safe client request id or generate a new UUID4 hex id."""

    for key, value in scope.get("headers", []):
        if key.lower() != b"x-request-id":
            continue
        try:
            candidate = value.decode("latin-1").strip()
        except Exception:  # noqa: BLE001 - malformed header bytes are ignored
            candidate = ""
        if _REQUEST_ID_RE.fullmatch(candidate):
            return candidate
        break
    return uuid.uuid4().hex


def _duration_ms(started: float) -> float:
    """Return elapsed wall time rounded to hundredths of a millisecond."""

    return round((time.perf_counter() - started) * 1000, 2)


class RequestLoggingMiddleware:
    """Pure ASGI middleware logging request method, path, status and duration.

    It accepts a safe ``X-Request-ID`` header (up to 128 characters of
    ``[A-Za-z0-9._-]``) or generates a UUID4 hex id, binds it to the request
    context via :func:`vidtrans.logging.set_request_id`, and returns it in the
    response header. Query strings, request bodies and headers are never
    logged. Unhandled exceptions are logged with their redacted traceback and
    converted to a JSON ``500`` response with the request id when the response
    has not started yet; streaming responses pass through untouched.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Wrap one HTTP request; non-HTTP scopes pass straight through."""

        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id(scope)
        token = set_request_id(request_id)
        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", "") or "")
        started = time.perf_counter()
        status_code: int | None = None
        response_started = False
        try:
            state = scope.setdefault("state", {})
            if isinstance(state, dict):
                state["request_id"] = request_id
        except Exception:  # noqa: BLE001 - state is a convenience only
            pass

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                response_started = True
                try:
                    raw_headers = list(message.get("headers", []))
                    filtered = [
                        (key, value)
                        for key, value in raw_headers
                        if key.lower() != b"x-request-id"
                    ]
                    filtered.append((b"x-request-id", request_id.encode("ascii")))
                    message["headers"] = filtered
                except Exception:  # noqa: BLE001 - never break response delivery
                    pass
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception as exc:
                error_type = type(exc).__name__
                error_status = status_code or 500
                _safe_log_event(
                    "http.request.error",
                    level="error",
                    message=f"{method} {path} failed: {error_type}",
                    method=method,
                    path=path,
                    status_code=error_status,
                    duration_ms=_duration_ms(started),
                    error_type=error_type,
                    exception=traceback.format_exc(),
                )
                if response_started:
                    raise
                status_code = 500
                response = JSONResponse(
                    status_code=500,
                    content={"code": "internal_error", "message": _INTERNAL_ERROR_MESSAGE},
                    headers={REQUEST_ID_HEADER: request_id},
                )
                await response(scope, receive, send_wrapper)
        finally:
            if status_code is None:
                status_code = 500
            _safe_log_event(
                "http.request",
                message=f"{method} {path} -> {status_code}",
                method=method,
                path=path,
                status_code=status_code,
                duration_ms=_duration_ms(started),
            )
            reset_request_id(token)


def install_request_logging(app: Any) -> None:
    """Install :class:`RequestLoggingMiddleware` on a FastAPI/Starlette app once.

    Args:
        app: FastAPI or Starlette application instance.

    Side effects:
        Adds the middleware to the app if it is not already present. Safe to
        call from application factories and tests repeatedly.
    """

    try:
        existing = getattr(app, "user_middleware", [])
        for item in existing:
            if getattr(item, "cls", None) is RequestLoggingMiddleware:
                return
        app.add_middleware(RequestLoggingMiddleware)
    except Exception:  # noqa: BLE001 - logging setup must not prevent app creation
        return

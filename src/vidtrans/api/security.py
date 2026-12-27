"""Optional single-user authentication and same-origin CSRF protection."""

from __future__ import annotations

from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from vidtrans.config import Settings

SESSION_COOKIE = "vidtrans_session"
SESSION_MAX_AGE = 7 * 24 * 3600
_hasher = PasswordHasher()


def auth_enabled(settings: Settings) -> bool:
    """Return whether built-in single-user auth is configured."""

    return bool(settings.auth_password_hash and settings.auth_password_hash.get_secret_value())


def verify_password(settings: Settings, password: str) -> bool:
    """Verify a password against the configured Argon2 hash."""

    if not auth_enabled(settings):
        return True
    password_hash = settings.auth_password_hash
    if password_hash is None:
        return False
    try:
        return _hasher.verify(password_hash.get_secret_value(), password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.resolve_secret_key(), salt="vidtrans-session")


def make_session(settings: Settings) -> str:
    """Create a signed session cookie value."""

    return _serializer(settings).dumps({"sub": "single-user"})


def session_valid(settings: Settings, token: str | None) -> bool:
    """Validate a session cookie signature and age."""

    if not token:
        return False
    try:
        _serializer(settings).loads(token, max_age=SESSION_MAX_AGE)
        return True
    except (BadSignature, SignatureExpired):
        return False


def _trusted_proxy_auth(request: Request) -> bool:
    settings: Settings = request.app.state.settings
    if not settings.trust_proxy_auth:
        return False
    forwarded = request.headers.get("x-forwarded-user", "").strip()
    return bool(forwarded) and request.client is not None and request.client.host in {
        "127.0.0.1",
        "::1",
    }


def auth_required(settings: Settings) -> bool:
    """Return whether API requests must carry a session or proxy identity."""

    return auth_enabled(settings) or bool(settings.trust_proxy_auth)


def proxy_auth_required(settings: Settings) -> bool:
    """Return whether trusted-proxy authentication is the active auth mode."""

    return bool(settings.trust_proxy_auth) and not auth_enabled(settings)


def require_auth(request: Request) -> None:
    """FastAPI dependency enforcing login or trusted-proxy identity."""

    settings: Settings = request.app.state.settings
    if _trusted_proxy_auth(request):
        return
    if auth_enabled(settings) and session_valid(settings, request.cookies.get(SESSION_COOKIE)):
        return
    if auth_required(settings):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "unauthorized", "message": "请先登录"},
        )


def check_same_origin(request: Request) -> None:
    """Reject state-changing requests whose Origin/Referer is another site."""

    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return
    parsed = urlsplit(origin)
    request_host = request.headers.get("host") or request.url.netloc
    if parsed.netloc.lower() != request_host.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "csrf_rejected", "message": "跨站请求被拒绝"},
        )

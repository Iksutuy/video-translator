"""FastAPI application factory."""

from __future__ import annotations

import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from vidtrans import __version__
from vidtrans.api.deps import MAX_CONCURRENT_PROBES
from vidtrans.api.middleware import install_request_logging
from vidtrans.api.routers import diagnostics, environment, media, system, tasks
from vidtrans.api.routers import settings as settings_router
from vidtrans.config import Settings, load_settings
from vidtrans.domain.errors import (
    AsrError,
    AuthError,
    ConfigError,
    DownloadError,
    NotFoundError,
    ValidationError,
    VidtransError,
)
from vidtrans.infra.db import engine_from_settings, make_session_factory
from vidtrans.infra.migrate import run_migrations
from vidtrans.infra.queue import TaskQueue
from vidtrans.infra.repository import CacheRepository, SettingsRepository, TaskRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.logging import configure_logging, redact_text, set_redaction_secrets
from vidtrans.pipeline.runtime import RuntimeBackend
from vidtrans.services.settings_service import SettingsService


def _redact_error_content(app: FastAPI, content: dict[str, Any]) -> dict[str, Any]:
    """Redact configured secrets from user-facing error payloads."""

    try:
        secrets = app.state.settings_service.secret_values()
    except Exception:  # noqa: BLE001 - never fail while reporting an error
        secrets = []
    for key in ("message", "detail"):
        value = content.get(key)
        if isinstance(value, str):
            content[key] = redact_text(value, secrets)
    return content


def _status_for(exc: VidtransError) -> int:
    if isinstance(exc, NotFoundError):
        return 404
    if isinstance(exc, AuthError):
        return 401
    if isinstance(exc, (ValidationError, ConfigError, AsrError)):
        return 400
    if isinstance(exc, DownloadError):
        return 502
    return 500


def create_app(
    settings: Settings | None = None,
    providers: Any | None = None,
    client_factory: Any | None = None,
) -> FastAPI:
    """Create the application.

    ``providers`` is an optional dependency-injected backend used by tests and
    smoke runs; production uses the real provider container.
    """

    settings = settings or load_settings()
    settings.ensure_dirs()
    configure_logging(settings.log_level, data_dir=settings.data_path)
    run_migrations(settings)
    engine = engine_from_settings(settings)
    session_factory = make_session_factory(engine)
    repository = TaskRepository(session_factory)
    queue = TaskQueue(repository, stale_after_s=settings.stale_after_s)
    secret_store = SecretStore.from_settings(settings)
    settings_repository = SettingsRepository(session_factory, secret_store)
    settings_service = SettingsService(settings_repository, settings)
    with suppress(Exception):
        # Logging redaction must never block startup.
        set_redaction_secrets(settings_service.secret_values())
    cache = CacheRepository(session_factory)
    backend = providers if providers is not None else RuntimeBackend(
        settings, settings_service, cache, client_factory=client_factory
    )

    app = FastAPI(
        title="Video Translator",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    install_request_logging(app)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.repository = repository
    app.state.queue = queue
    app.state.settings_service = settings_service
    app.state.cache = cache
    app.state.backend = backend
    app.state.providers = providers
    app.state.client_factory = client_factory
    app.state.parse_cache = {}
    app.state.parse_lock = threading.Lock()
    app.state.parse_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_PROBES)

    app.include_router(system.router)
    app.include_router(tasks.router)
    app.include_router(settings_router.router)
    app.include_router(media.router)
    app.include_router(environment.router)
    app.include_router(diagnostics.router)

    @app.exception_handler(VidtransError)
    async def handle_vidtrans_error(request: Request, exc: VidtransError) -> JSONResponse:
        content = _redact_error_content(request.app, exc.to_dict())
        return JSONResponse(status_code=_status_for(exc), content=content)

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict):
            content = exc.detail
        else:
            content = {"code": "http_error", "message": str(exc.detail)}
        content = _redact_error_content(request.app, content)
        return JSONResponse(status_code=exc.status_code, content=content, headers=exc.headers)

    _mount_frontend(app, settings)
    return app


def _frontend_dist(settings: Settings) -> Path | None:
    candidates: list[Path] = []
    if settings.web_dist_dir:
        candidates.append(Path(settings.web_dist_dir))
    candidates.append(Path(__file__).resolve().parents[3] / "web" / "dist")
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built SPA and fall back to index.html for client routes."""

    dist = _frontend_dist(settings)
    if dist is None:
        @app.get("/", include_in_schema=False)
        def missing_frontend() -> dict[str, str]:
            return {"message": "前端尚未构建；请在 web/ 运行 pnpm install && pnpm build"}
        return
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith("api"):
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "接口不存在"})
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")

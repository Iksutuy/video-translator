"""FastAPI application factory."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from vidtrans import __version__
from vidtrans.config import Settings, load_settings
from vidtrans.logging import configure_logging


def create_app(
    settings: Settings | None = None,
    providers: Any | None = None,
) -> FastAPI:
    """Create the application.

    ``providers`` is an optional dependency-injected container used by tests
    and smoke runs; production uses the default real providers.
    """

    settings = settings or load_settings()
    settings.ensure_dirs()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Video Translator",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.providers = providers

    @app.get("/api/v1/health")
    def health() -> dict[str, object]:
        """Liveness endpoint used by Docker and CI smoke tests."""

        return {"status": "ok", "version": __version__}

    return app

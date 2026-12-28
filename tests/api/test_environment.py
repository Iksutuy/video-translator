"""Environment management API tests (status, preflight, mutations and auth)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.fakes import FakeBackend
from vidtrans.api.app import create_app
from vidtrans.api.routers import environment as environment_router
from vidtrans.config import Settings
from vidtrans.domain.errors import NotFoundError, ValidationError


def _status_stub() -> dict[str, Any]:
    return {
        "ok": True,
        "required_ok": True,
        "checked_at": "2026-12-28T00:00:00+00:00",
        "platform": "linux-x64",
        "checks": [],
        "tools": [],
        "models": [],
    }


def _make_client(settings: Settings) -> TestClient:
    app = create_app(settings, providers=FakeBackend())
    registered = any(
        getattr(route, "path", "").startswith("/api/v1/environment")
        or str(getattr(getattr(route, "original_router", None), "prefix", "")).startswith(
            "/api/v1/environment"
        )
        for route in app.routes
    )
    if not registered:
        app.include_router(environment_router.router)
        included = app.routes.pop()
        catch_all = next(
            (
                index
                for index, route in enumerate(app.routes)
                if getattr(route, "path", None) == "/{full_path:path}"
            ),
            len(app.routes),
        )
        app.routes.insert(catch_all, included)
    return TestClient(app)


def _auth_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        auth_password_hash=SecretStr(PasswordHasher().hash("pw")),
    )


def test_environment_and_preflight_return_status(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        environment_router, "build_environment_status", lambda _settings: _status_stub()
    )
    client = _make_client(settings)
    data = client.get("/api/v1/environment")
    assert data.status_code == 200
    assert data.json() == _status_stub()

    preflight = client.get("/api/v1/environment/preflight")
    assert preflight.status_code == 200
    assert preflight.json() == _status_stub()


def test_preflight_environment_and_mutations_require_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status_calls: list[Any] = []
    monkeypatch.setattr(
        environment_router,
        "build_environment_status",
        lambda _settings: status_calls.append(True) or _status_stub(),
    )
    monkeypatch.setattr(environment_router, "install_tool", lambda *a, **k: "2026.12.12")
    client = _make_client(_auth_settings(tmp_path))

    assert client.get("/api/v1/environment/preflight").status_code == 401
    assert client.get("/api/v1/environment").status_code == 401
    assert (
        client.post(
            "/api/v1/environment/tools/yt-dlp/install", json={"version": "2026.12.12"}
        ).status_code
        == 401
    )

    login = client.post("/api/v1/auth/login", json={"password": "pw"})
    assert login.status_code == 200
    assert client.get("/api/v1/environment/preflight").status_code == 200
    assert login.status_code == 200
    assert client.get("/api/v1/environment").status_code == 200

    csrf = client.post(
        "/api/v1/environment/tools/yt-dlp/install",
        json={"version": "2026.12.12"},
        headers={"Origin": "https://evil.example"},
    )
    assert csrf.status_code == 403
    assert csrf.json()["code"] == "csrf_rejected"

    ok = client.post(
        "/api/v1/environment/tools/yt-dlp/install",
        json={"version": "2026.12.12"},
        headers={"Origin": "http://testserver"},
    )
    assert ok.status_code == 200
    assert ok.json() == _status_stub()


def test_tool_and_model_mutations_call_runtime_and_return_status(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        environment_router, "build_environment_status", lambda _settings: _status_stub()
    )
    monkeypatch.setattr(
        environment_router,
        "install_tool",
        lambda s, tool, version: calls.append(("install", (tool, version))) or version,
    )
    monkeypatch.setattr(
        environment_router,
        "activate_tool",
        lambda s, tool, version: calls.append(("activate", (tool, version))) or version,
    )
    monkeypatch.setattr(
        environment_router,
        "rollback_tool",
        lambda s, tool: calls.append(("rollback", tool)) or "1.0.0",
    )
    monkeypatch.setattr(
        environment_router,
        "delete_tool_version",
        lambda s, tool, version: calls.append(("delete", (tool, version))),
    )
    monkeypatch.setattr(
        environment_router,
        "download_model",
        lambda s, name: calls.append(("model_download", name)) or Path("/tmp/model"),
    )
    monkeypatch.setattr(
        environment_router,
        "delete_model",
        lambda s, name: calls.append(("model_delete", name)),
    )
    client = _make_client(settings)

    install = client.post(
        "/api/v1/environment/tools/yt-dlp/install", json={"version": "2026.12.12"}
    )
    assert install.status_code == 200
    assert install.json() == _status_stub()
    install_latest = client.post("/api/v1/environment/tools/yt-dlp/install", json={})
    assert install_latest.status_code == 200
    install_empty = client.post("/api/v1/environment/tools/yt-dlp/install")
    assert install_empty.status_code == 200

    activate = client.post(
        "/api/v1/environment/tools/yt-dlp/activate", json={"version": "2026.12.12"}
    )
    assert activate.status_code == 200
    assert activate.json() == _status_stub()

    rollback = client.post("/api/v1/environment/tools/yt-dlp/rollback")
    assert rollback.status_code == 200
    assert rollback.json() == _status_stub()

    delete = client.delete("/api/v1/environment/tools/yt-dlp/versions/2026.12.12")
    assert delete.status_code == 200
    assert delete.json() == _status_stub()

    model_download = client.post("/api/v1/environment/models/small/download")
    assert model_download.status_code == 200
    assert model_download.json() == _status_stub()

    model_delete = client.delete("/api/v1/environment/models/small")
    assert model_delete.status_code == 200
    assert model_delete.json() == _status_stub()

    assert calls == [
        ("install", ("yt-dlp", "2026.12.12")),
        ("install", ("yt-dlp", None)),
        ("install", ("yt-dlp", None)),
        ("activate", ("yt-dlp", "2026.12.12")),
        ("rollback", "yt-dlp"),
        ("delete", ("yt-dlp", "2026.12.12")),
        ("model_download", "small"),
        ("model_delete", "small"),
    ]


def test_mutation_errors_map_to_api_status_codes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        environment_router, "build_environment_status", lambda _settings: _status_stub()
    )

    def bad_install(*_args: Any, **_kwargs: Any) -> str:
        raise ValidationError("bad version")

    def missing_delete(*_args: Any, **_kwargs: Any) -> None:
        raise NotFoundError("missing version")

    monkeypatch.setattr(environment_router, "install_tool", bad_install)
    monkeypatch.setattr(environment_router, "delete_tool_version", missing_delete)
    client = _make_client(settings)

    bad = client.post("/api/v1/environment/tools/yt-dlp/install", json={"version": "../x"})
    assert bad.status_code == 400
    assert bad.json()["code"] == "validation_error"
    assert bad.json()["message"] == "bad version"

    missing = client.delete("/api/v1/environment/tools/yt-dlp/versions/1.0.0")
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"

    no_version = client.post("/api/v1/environment/tools/yt-dlp/activate", json={})
    assert no_version.status_code == 400
    assert no_version.json()["code"] == "validation_error"

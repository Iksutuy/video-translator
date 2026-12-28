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
from vidtrans.runtime import models
from vidtrans.runtime import status as runtime_status
from vidtrans.runtime.resolver import ResolvedTool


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
        environment_router,
        "get_environment_status",
        lambda _settings, **_kwargs: _status_stub(),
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
        "get_environment_status",
        lambda _settings, **_kwargs: status_calls.append(True) or _status_stub(),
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
        environment_router,
        "get_environment_status",
        lambda _settings, **_kwargs: _status_stub(),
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
        environment_router,
        "get_environment_status",
        lambda _settings, **_kwargs: _status_stub(),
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


def test_environment_lists_all_catalog_models(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(tool: str) -> ResolvedTool:
        return ResolvedTool(
            tool=tool,
            source="missing",
            path=None,
            command=(),
            ok=False,
            message=f"{tool} not found",
        )

    monkeypatch.setattr(runtime_status, "resolve_ytdlp", lambda *a, **k: missing("yt-dlp"))
    monkeypatch.setattr(runtime_status, "resolve_ffmpeg", lambda *a, **k: missing("ffmpeg"))
    monkeypatch.setattr(runtime_status, "resolve_ffprobe", lambda *a, **k: missing("ffprobe"))
    monkeypatch.setattr(
        "vidtrans.cli.collect_checks",
        lambda *a, **k: {"ok": True, "required_failures": [], "warnings": [], "checks": []},
    )
    client = _make_client(settings)

    response = client.get("/api/v1/environment")
    assert response.status_code == 200
    entries = response.json()["models"]
    assert [entry["name"] for entry in entries] == [
        "tiny",
        "base",
        "small",
        "medium",
        "large-v3",
        "large-v3-turbo",
        "x-asr-zh-en",
        "sensevoice-small",
        "qwen3-asr-0.6b",
    ]
    by_name = {entry["name"]: entry for entry in entries}
    assert by_name["large-v3-turbo"]["kind"] == "whisper"
    assert by_name["large-v3-turbo"]["revision"] == (
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
    )
    assert by_name["x-asr-zh-en"]["kind"] == "sherpa_x_asr"
    assert by_name["x-asr-zh-en"]["languages"] == ["zh", "en"]
    assert by_name["sensevoice-small"]["kind"] == "sherpa_sense_voice"
    assert by_name["qwen3-asr-0.6b"]["kind"] == "sherpa_qwen3_asr"
    for entry in entries:
        assert {
            "name",
            "label",
            "installed",
            "size_bytes",
            "download_bytes",
            "revision",
            "installed_at",
            "kind",
            "languages",
            "license",
            "notes",
        } <= set(entry)
        assert entry["installed"] is False


def test_model_mutation_lock_errors_map_to_validation_error(settings: Settings) -> None:
    client = _make_client(settings)
    busy = "模型正在使用或被其他任务占用，请稍后重试"
    with models.model_lease(settings, "small"):
        download = client.post("/api/v1/environment/models/small/download")
        assert download.status_code == 400
        assert download.json()["code"] == "validation_error"
        assert download.json()["message"] == busy
        delete = client.delete("/api/v1/environment/models/small")
        assert delete.status_code == 400
        assert delete.json()["code"] == "validation_error"
        assert delete.json()["message"] == busy

    after = client.delete("/api/v1/environment/models/small")
    assert after.status_code == 404
    assert after.json()["code"] == "not_found"


@pytest.fixture(autouse=True)
def _clear_environment_status_cache() -> None:
    runtime_status.clear_status_cache()
    yield
    runtime_status.clear_status_cache()


def test_environment_cache_refresh_and_force(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def stub_build(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        calls.append(dict(kwargs))
        payload = _status_stub()
        payload["checked_at"] = f"2026-12-28T00:00:0{len(calls)}+00:00"
        return payload

    monkeypatch.setattr(runtime_status, "build_environment_status", stub_build)
    client = _make_client(settings)

    first = client.get("/api/v1/environment")
    assert first.status_code == 200
    assert first.json()["checked_at"].endswith("01+00:00")
    second = client.get("/api/v1/environment/preflight")
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(calls) == 1

    refreshed = client.get("/api/v1/environment/preflight", params={"refresh": "1"})
    assert refreshed.status_code == 200
    assert refreshed.json()["checked_at"].endswith("02+00:00")
    assert len(calls) == 2

    forced = client.get("/api/v1/environment", params={"force": "1"})
    assert forced.status_code == 200
    assert forced.json()["checked_at"].endswith("03+00:00")
    assert len(calls) == 3

    cached = client.get("/api/v1/environment")
    assert cached.status_code == 200
    assert cached.json() == forced.json()
    assert len(calls) == 3


def test_mutations_invalidate_status_cache(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def stub_build(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        calls.append(1)
        payload = _status_stub()
        payload["checked_at"] = f"stub-{len(calls)}"
        return payload

    monkeypatch.setattr(runtime_status, "build_environment_status", stub_build)
    monkeypatch.setattr(
        environment_router, "install_tool", lambda *a, **k: "2026.12.12"
    )
    monkeypatch.setattr(
        environment_router, "activate_tool", lambda *a, **k: "2026.12.12"
    )
    monkeypatch.setattr(
        environment_router, "rollback_tool", lambda *a, **k: "2026.12.12"
    )
    monkeypatch.setattr(
        environment_router, "delete_tool_version", lambda *a, **k: None
    )
    monkeypatch.setattr(
        environment_router,
        "download_model",
        lambda *a, **k: Path("/tmp/model"),
    )
    monkeypatch.setattr(environment_router, "delete_model", lambda *a, **k: None)
    client = _make_client(settings)

    assert client.get("/api/v1/environment").status_code == 200
    assert client.get("/api/v1/environment").status_code == 200
    assert len(calls) == 1
    generation = runtime_status.status_cache_info()["generation"]

    mutations = [
        lambda: client.post(
            "/api/v1/environment/tools/yt-dlp/install",
            json={"version": "2026.12.12"},
        ),
        lambda: client.post(
            "/api/v1/environment/tools/yt-dlp/activate",
            json={"version": "2026.12.12"},
        ),
        lambda: client.post("/api/v1/environment/tools/yt-dlp/rollback"),
        lambda: client.delete(
            "/api/v1/environment/tools/yt-dlp/versions/2026.11.11"
        ),
        lambda: client.post("/api/v1/environment/models/small/download"),
        lambda: client.delete("/api/v1/environment/models/small"),
    ]
    expected = 1
    for mutation in mutations:
        response = mutation()
        assert response.status_code == 200, response.text
        expected += 1
        assert len(calls) == expected
        assert client.get("/api/v1/environment").status_code == 200
        assert len(calls) == expected

    info = runtime_status.status_cache_info()
    assert info["generation"] == generation + len(mutations)


def test_repair_route_contract_auth_and_same_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[tuple[Settings, str | None]] = []
    stub_response = {
        "results": [{"check": "font", "status": "repaired", "message": "已修复"}],
        "status": _status_stub(),
    }

    def fake_repair(settings_arg: Settings, check: str | None) -> dict[str, Any]:
        captured.append((settings_arg, check))
        return stub_response

    monkeypatch.setattr(environment_router, "repair_environment", fake_repair)
    client = _make_client(_auth_settings(tmp_path))

    assert (
        client.post("/api/v1/environment/repair", json={}).status_code == 401
    )
    login = client.post("/api/v1/auth/login", json={"password": "pw"})
    assert login.status_code == 200

    csrf = client.post(
        "/api/v1/environment/repair",
        json={},
        headers={"Origin": "https://evil.example"},
    )
    assert csrf.status_code == 403
    assert csrf.json()["code"] == "csrf_rejected"

    one_click = client.post(
        "/api/v1/environment/repair",
        json={"check": None},
        headers={"Origin": "http://testserver"},
    )
    assert one_click.status_code == 200
    assert one_click.json() == stub_response

    single = client.post(
        "/api/v1/environment/repair",
        json={"check": "font"},
        headers={"Origin": "http://testserver"},
    )
    assert single.status_code == 200
    assert single.json() == stub_response

    empty = client.post(
        "/api/v1/environment/repair",
        json={},
        headers={"Origin": "http://testserver"},
    )
    assert empty.status_code == 200

    assert [check for _settings, check in captured] == [None, "font", None]


def test_repair_route_maps_unknown_check_to_validation_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise ValidationError("未知的环境检查项: nope")

    monkeypatch.setattr(environment_router, "repair_environment", fail)
    client = _make_client(settings)

    response = client.post(
        "/api/v1/environment/repair", json={"check": "nope"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"

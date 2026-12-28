"""Diagnostics log listing, tailing and download tests."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from vidtrans.api.routers import diagnostics, system
from vidtrans.config import Settings


def _make_app(settings: Settings) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.include_router(diagnostics.router)
    return app


def _make_auth_app(settings: Settings) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.include_router(system.router)
    app.include_router(diagnostics.router)
    return app


@pytest.fixture()
def logs_settings(settings: Settings) -> Settings:
    logs_dir = settings.logs_dir
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "app.jsonl").write_text(
        '{"event":"a"}\n{"event":"b"}\n{"event":"c"}\n', encoding="utf-8"
    )
    (logs_dir / "app.jsonl.1").write_text('{"event":"old"}\n', encoding="utf-8")
    (logs_dir / "worker.log").write_text("line one\nline two\n", encoding="utf-8")
    (logs_dir / "empty.log").write_text("", encoding="utf-8")
    (logs_dir / "notes.txt").write_text("ignore me", encoding="utf-8")
    nested = logs_dir / "sub"
    nested.mkdir()
    (nested / "nested.jsonl").write_text("{}\n", encoding="utf-8")
    return settings


def test_list_logs_filters_sorts_and_reports_metadata(logs_settings: Settings) -> None:
    client = TestClient(_make_app(logs_settings))
    response = client.get("/api/v1/diagnostics/logs")
    assert response.status_code == 200
    body = response.json()
    assert body["dir"] == str(logs_settings.logs_dir)
    assert [item["name"] for item in body["files"]] == [
        "app.jsonl",
        "app.jsonl.1",
        "empty.log",
        "worker.log",
    ]
    for item in body["files"]:
        assert set(item) == {"name", "size_bytes", "modified_at"}
        path = logs_settings.logs_dir / item["name"]
        assert item["size_bytes"] == path.stat().st_size
        parsed = datetime.fromisoformat(item["modified_at"].replace("Z", "+00:00"))
        assert parsed.tzinfo is not None


def test_list_logs_handles_missing_directory(settings: Settings) -> None:
    if settings.logs_dir.exists():
        for entry in settings.logs_dir.iterdir():
            entry.unlink()
        settings.logs_dir.rmdir()
    client = TestClient(_make_app(settings))
    response = client.get("/api/v1/diagnostics/logs")
    assert response.status_code == 200
    assert response.json()["files"] == []
    assert client.get("/api/v1/diagnostics/logs/app.jsonl").status_code == 404


def test_tail_returns_last_lines_and_counts_total(logs_settings: Settings) -> None:
    client = TestClient(_make_app(logs_settings))

    response = client.get("/api/v1/diagnostics/logs/app.jsonl", params={"tail": 2})
    assert response.status_code == 200
    assert response.json() == {
        "name": "app.jsonl",
        "lines": ['{"event":"b"}', '{"event":"c"}'],
        "total_lines": 3,
        "truncated": True,
    }

    response = client.get("/api/v1/diagnostics/logs/app.jsonl")
    assert response.status_code == 200
    body = response.json()
    assert body["lines"] == [
        '{"event":"a"}',
        '{"event":"b"}',
        '{"event":"c"}',
    ]
    assert body["total_lines"] == 3
    assert body["truncated"] is False

    response = client.get("/api/v1/diagnostics/logs/worker.log", params={"tail": 1})
    assert response.status_code == 200
    assert response.json() == {
        "name": "worker.log",
        "lines": ["line two"],
        "total_lines": 2,
        "truncated": True,
    }

    response = client.get("/api/v1/diagnostics/logs/empty.log")
    assert response.status_code == 200
    assert response.json() == {
        "name": "empty.log",
        "lines": [],
        "total_lines": 0,
        "truncated": False,
    }

    response = client.get("/api/v1/diagnostics/logs/app.jsonl.1")
    assert response.status_code == 200
    assert response.json()["lines"] == ['{"event":"old"}']


def test_tail_rejects_invalid_tail_and_missing_files(logs_settings: Settings) -> None:
    client = TestClient(_make_app(logs_settings))
    assert client.get(
        "/api/v1/diagnostics/logs/app.jsonl", params={"tail": 0}
    ).status_code == 422
    assert client.get(
        "/api/v1/diagnostics/logs/app.jsonl", params={"tail": 5001}
    ).status_code == 422
    assert client.get("/api/v1/diagnostics/logs/missing.jsonl").status_code == 404
    assert client.get("/api/v1/diagnostics/logs/missing.log.2").status_code == 404


def test_invalid_log_names_are_rejected(logs_settings: Settings) -> None:
    client = TestClient(_make_app(logs_settings))
    for name in ("notes.txt", "app.jsonl.bak", "app.jsonl.1.2", ".hidden.jsonl"):
        response = client.get(f"/api/v1/diagnostics/logs/{name}")
        assert response.status_code == 400, name
        assert client.get(f"/api/v1/diagnostics/logs/{name}/download").status_code == 400


def test_traversal_and_symlink_escape_are_rejected(logs_settings: Settings) -> None:
    outside = logs_settings.data_path / "secret.jsonl"
    outside.write_text('{"secret":"outside"}\n', encoding="utf-8")
    link = logs_settings.logs_dir / "link.jsonl"
    link.symlink_to(outside)
    client = TestClient(_make_app(logs_settings))

    for url in (
        "/api/v1/diagnostics/logs/..%2Fsecret.jsonl",
        "/api/v1/diagnostics/logs/..%5Csecret.jsonl",
        "/api/v1/diagnostics/logs/%2e%2e%2fsecret.jsonl",
    ):
        response = client.get(url)
        assert response.status_code in {400, 404}, url
        assert '"secret":"outside"' not in response.text

    response = client.get("/api/v1/diagnostics/logs/link.jsonl")
    assert response.status_code == 400
    assert "outside" not in response.text
    response = client.get("/api/v1/diagnostics/logs/link.jsonl/download")
    assert response.status_code == 400
    assert "outside" not in response.text


def test_download_returns_text_attachment(logs_settings: Settings) -> None:
    client = TestClient(_make_app(logs_settings))
    response = client.get("/api/v1/diagnostics/logs/app.jsonl/download")
    assert response.status_code == 200
    assert response.content == (logs_settings.logs_dir / "app.jsonl").read_bytes()
    assert response.headers["content-type"].startswith("text/plain")
    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition
    assert "app.jsonl" in disposition
    assert client.get("/api/v1/diagnostics/logs/missing.jsonl/download").status_code == 404


def test_diagnostics_requires_auth_when_enabled(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        auth_password_hash=SecretStr(PasswordHasher().hash("pw")),
    )
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    (settings.logs_dir / "app.jsonl").write_text("{}\n", encoding="utf-8")
    client = TestClient(_make_auth_app(settings))
    assert client.get("/api/v1/diagnostics/logs").status_code == 401
    assert client.get("/api/v1/diagnostics/logs/app.jsonl").status_code == 401
    assert client.get("/api/v1/diagnostics/logs/app.jsonl/download").status_code == 401
    login = client.post("/api/v1/auth/login", json={"password": "pw"})
    assert login.status_code == 200
    assert client.get("/api/v1/diagnostics/logs").status_code == 200
    assert client.get("/api/v1/diagnostics/logs/app.jsonl").status_code == 200

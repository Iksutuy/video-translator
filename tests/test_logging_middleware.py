"""Tests for the request logging middleware."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from vidtrans.api.middleware import RequestLoggingMiddleware, install_request_logging
from vidtrans.logging import (
    configure_logging,
    get_request_id,
    register_redaction_secrets,
    set_redaction_secrets,
)


@pytest.fixture()
def log_path(tmp_path: Path) -> Iterator[Path]:
    """Configure JSONL logging for one test and reset state afterwards."""

    set_redaction_secrets([])
    configure_logging("DEBUG", data_dir=tmp_path / "data")
    yield tmp_path / "data" / "logs" / "app.jsonl"
    set_redaction_secrets([])
    configure_logging("INFO", data_dir=None)


def _read_events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def make_app() -> FastAPI:
    """Build a minimal app carrying the request logging middleware."""

    app = FastAPI()

    @app.get("/ping")
    def ping(request: Request) -> dict[str, object]:
        return {
            "ok": True,
            "request_id": get_request_id(),
            "client_header": request.headers.get("x-request-id"),
        }

    @app.get("/fail")
    def fail() -> None:
        raise RuntimeError("boom sk-mw-secret-123456")

    @app.get("/stream")
    def stream() -> StreamingResponse:
        async def events():
            yield b"data: one\n\n"
            await asyncio.sleep(0.01)
            yield b"data: two\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    install_request_logging(app)
    return app


def test_install_request_logging_is_idempotent() -> None:
    app = FastAPI()
    install_request_logging(app)
    install_request_logging(app)
    middleware = [item for item in app.user_middleware if item.cls is RequestLoggingMiddleware]
    assert len(middleware) == 1


def test_middleware_generates_and_propagates_request_id(log_path: Path) -> None:
    client = TestClient(make_app())
    response = client.get(
        "/ping",
        params={"token": "query-should-not-be-logged"},
        headers={"Authorization": "Bearer sk-header-secret-123456"},
    )
    assert response.status_code == 200
    request_id = response.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    assert response.json()["request_id"] == request_id

    events = _read_events(log_path)
    requests = [event for event in events if event["event"] == "http.request"]
    assert len(requests) == 1
    event = requests[0]
    assert event["request_id"] == request_id
    assert event["method"] == "GET"
    assert event["path"] == "/ping"
    assert event["status_code"] == 200
    assert isinstance(event["duration_ms"], (int, float))
    assert event["duration_ms"] >= 0
    raw = log_path.read_text(encoding="utf-8")
    assert "query-should-not-be-logged" not in raw
    assert "sk-header-secret-123456" not in raw
    assert "Bearer" not in raw


def test_middleware_propagates_safe_client_request_id(log_path: Path) -> None:
    client = TestClient(make_app())
    response = client.get("/ping", headers={"X-Request-ID": "client-req_123.abc"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "client-req_123.abc"
    events = _read_events(log_path)
    requests = [event for event in events if event["event"] == "http.request"]
    assert requests[0]["request_id"] == "client-req_123.abc"


def test_middleware_rejects_unsafe_client_request_id(log_path: Path) -> None:
    client = TestClient(make_app())
    for bad in ("x" * 200, "bad id with spaces", "bad/id"):
        response = client.get("/ping", headers={"X-Request-ID": bad})
        assert response.status_code == 200
        generated = response.headers["x-request-id"]
        assert generated != bad
        assert re.fullmatch(r"[0-9a-f]{32}", generated)
    raw = log_path.read_text(encoding="utf-8")
    assert "x" * 200 not in raw
    assert "bad id with spaces" not in raw
    assert "bad/id" not in raw


def test_middleware_logs_unhandled_exception_with_traceback(log_path: Path) -> None:
    register_redaction_secrets(["sk-mw-secret-123456"])
    client = TestClient(make_app())
    response = client.get("/fail")
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    request_id = response.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)

    events = _read_events(log_path)
    errors = [event for event in events if event["event"] == "http.request.error"]
    assert len(errors) == 1
    error = errors[0]
    assert error["level"] == "ERROR"
    assert error["request_id"] == request_id
    assert error["path"] == "/fail"
    assert error["status_code"] == 500
    assert "Traceback" in str(error["exception"])
    assert "RuntimeError" in str(error["exception"])
    raw = log_path.read_text(encoding="utf-8")
    assert "sk-mw-secret-123456" not in raw
    assert "[REDACTED]" in raw

    requests = [event for event in events if event["event"] == "http.request"]
    assert len(requests) == 1
    assert requests[0]["status_code"] == 500
    assert requests[0]["request_id"] == request_id


def test_middleware_does_not_break_sse_streaming(log_path: Path) -> None:
    client = TestClient(make_app())
    with client.stream("GET", "/stream") as response:
        assert response.status_code == 200
        assert "x-request-id" in response.headers
        body = "".join(response.iter_text())
    assert "data: one" in body
    assert "data: two" in body

    events = _read_events(log_path)
    requests = [event for event in events if event["event"] == "http.request"]
    assert len(requests) == 1
    assert requests[0]["path"] == "/stream"
    assert requests[0]["status_code"] == 200


def test_middleware_survives_logging_failure(
    log_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vidtrans.api.middleware as middleware

    def broken_log_event(*args: object, **kwargs: object) -> None:
        raise RuntimeError("logger down")

    monkeypatch.setattr(middleware, "log_event", broken_log_event)
    client = TestClient(make_app())
    response = client.get("/ping")
    assert response.status_code == 200
    assert "x-request-id" in response.headers

"""Application factory and health endpoint tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from vidtrans.api.app import create_app


def test_health(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

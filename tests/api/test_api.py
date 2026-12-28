"""API contract tests: auth, options, parse, tasks, settings and SSE."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.fakes import FakeBackend
from vidtrans.api.app import create_app
from vidtrans.config import Settings

YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def make_client(settings: Settings, backend: FakeBackend | None = None, **kwargs) -> TestClient:
    app = create_app(settings, providers=backend or FakeBackend(), **kwargs)
    return TestClient(app)


def test_health_and_options(settings: Settings) -> None:
    client = make_client(settings)
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    options = client.get("/api/v1/options")
    assert options.status_code == 200
    data = options.json()
    for key in (
        "languages",
        "defaults",
        "subtitle_sources",
        "subtitle_modes",
        "dubbing_modes",
        "asr_providers",
        "local_asr_models",
        "style_presets",
        "encoders",
        "upload_backends",
        "tts",
        "capabilities",
    ):
        assert key in data
    assert data["defaults"]["target_language"] == "zh-CN"
    assert any(item["value"] == "local_cpu" for item in data["asr_providers"])
    models = data["local_asr_models"]
    assert [item["id"] for item in models] == [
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
    assert all(item["installed"] is False for item in models)
    by_id = {item["id"]: item for item in models}
    assert by_id["small"]["kind"] == "whisper"
    assert by_id["x-asr-zh-en"]["kind"] == "sherpa_x_asr"
    assert by_id["x-asr-zh-en"]["languages"] == ["zh", "en"]
    assert by_id["qwen3-asr-0.6b"]["languages"] == ["多语言（52 种）"]


def test_parse_and_task_lifecycle(settings: Settings) -> None:
    backend = FakeBackend()
    client = make_client(settings, backend)
    parsed = client.post("/api/v1/parse", json={"url": YOUTUBE})
    assert parsed.status_code == 200, parsed.text
    assert parsed.json()["title"] == "Fake video"
    assert parsed.json()["manual_subtitles"] == ["en"]

    bad = client.post("/api/v1/parse", json={"url": "https://evil.example.com/x"})
    assert bad.status_code == 400
    assert bad.json()["code"] == "unsafe_url"

    created = client.post("/api/v1/tasks", json={"url": YOUTUBE})
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["status"] == "queued"
    assert task["title"] == "Fake video"
    task_id = task["id"]
    assert len(task["stages"]) == 8

    listing = client.get("/api/v1/tasks")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == task_id

    cancelled = client.post(f"/api/v1/tasks/{task_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    retried = client.post(f"/api/v1/tasks/{task_id}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"
    again = client.post(f"/api/v1/tasks/{task_id}/retry")
    assert again.status_code == 409
    missing = client.get("/api/v1/tasks/nope")
    assert missing.status_code == 404


def test_auth_login_and_csrf(tmp_path: Path) -> None:
    password_hash = PasswordHasher().hash("s3cret")
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        auth_password_hash=SecretStr(password_hash),
    )
    client = make_client(settings)
    status = client.get("/api/v1/auth/status")
    assert status.json() == {"auth_enabled": True, "authenticated": False}
    assert client.get("/api/v1/options").status_code == 401

    wrong = client.post("/api/v1/auth/login", json={"password": "bad"})
    assert wrong.status_code == 401
    ok = client.post("/api/v1/auth/login", json={"password": "s3cret"})
    assert ok.status_code == 200
    assert client.get("/api/v1/options").status_code == 200
    assert client.get("/api/v1/auth/status").json()["authenticated"] is True

    cross = client.post(
        "/api/v1/parse", json={"url": YOUTUBE}, headers={"Origin": "https://evil.example"}
    )
    assert cross.status_code == 403

    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/options").status_code == 401


class FakeModels:
    def list(self):
        return [SimpleNamespace(id="fake")]


class FakeOpenAI:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.models = FakeModels()


def test_settings_masking_cookie_and_provider_test(settings: Settings, tmp_path: Path) -> None:
    client = make_client(settings, client_factory=FakeOpenAI)
    data = client.get("/api/v1/settings").json()
    assert data["providers"]["llm"]["api_key"] == ""
    assert data["cookies"]["youtube"]["configured"] is False

    updated = client.put(
        "/api/v1/settings",
        json={"providers": {"llm": {"api_key": "sk-secret", "model": "gpt-4o-mini"}}},
    )
    assert updated.status_code == 200
    assert updated.json()["providers"]["llm"]["api_key"] == "••••"
    app = client.app
    assert app.state.settings_service.get_provider("llm")["api_key"] == "sk-secret"
    # Masked input preserves the stored secret.
    client.put(
        "/api/v1/settings",
        json={"providers": {"llm": {"api_key": "••••", "model": "gpt-4o"}}},
    )
    assert app.state.settings_service.get_provider("llm")["api_key"] == "sk-secret"

    tested = client.post("/api/v1/settings/test", json={"provider": "llm"})
    assert tested.status_code == 200 and tested.json()["ok"] is True

    cookie = "# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tFALSE\t0\tk\tv\n"
    uploaded = client.put(
        "/api/v1/settings/cookies/youtube",
        files={"file": ("cookies.txt", cookie.encode(), "text/plain")},
    )
    assert uploaded.status_code == 200
    assert client.get("/api/v1/settings").json()["cookies"]["youtube"]["configured"] is True
    deleted = client.delete("/api/v1/settings/cookies/youtube")
    assert deleted.json()["configured"] is False

    local_root = tmp_path / "uploads"
    client.put(
        "/api/v1/settings",
        json={"providers": {"upload": {"backend": "local", "local": {"root": str(local_root)}}}},
    )
    local_test = client.post("/api/v1/settings/test", json={"provider": "upload"})
    assert local_test.status_code == 200 and local_test.json()["ok"] is True
    assert local_root.exists()
    bad_cookie = client.put(
        "/api/v1/settings/cookies/youtube",
        files={"file": ("cookies.txt", b"not a cookie", "text/plain")},
    )
    assert bad_cookie.status_code == 400


def test_task_events_for_terminal_task(settings: Settings) -> None:
    client = make_client(settings)
    task = client.post("/api/v1/tasks", json={"url": YOUTUBE}).json()
    client.post(f"/api/v1/tasks/{task['id']}/cancel")
    with client.stream("GET", f"/api/v1/tasks/{task['id']}/events") as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert "event: update" in body
    assert '"status": "cancelled"' in body


def test_spa_static_fallback(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=\"root\">app</div>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        web_dist_dir=dist,
    )
    client = make_client(settings)
    assert client.get("/").text == '<div id="root">app</div>'
    assert client.get("/history").text == '<div id="root">app</div>'
    assert client.get("/assets/app.js").text == "console.log('ok')"
    assert client.get("/api/v1/does-not-exist").status_code == 404


def test_trusted_proxy_auth_requires_header_and_loopback(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        host="0.0.0.0",
        trust_proxy_auth=True,
    )
    app = create_app(settings, providers=FakeBackend())
    local = TestClient(app, client=("127.0.0.1", 12345))
    assert local.get("/api/v1/auth/status").json() == {
        "auth_enabled": True,
        "authenticated": False,
    }
    assert local.get("/api/v1/options").status_code == 401
    assert local.post("/api/v1/auth/login", json={"password": "x"}).json()["code"] == "proxy_auth_required"
    proxied = local.get("/api/v1/options", headers={"X-Forwarded-User": "alice"})
    assert proxied.status_code == 200
    assert (
        local.get("/api/v1/auth/status", headers={"X-Forwarded-User": "alice"}).json()["authenticated"]
        is True
    )
    remote = TestClient(app, client=("10.0.0.5", 12345))
    assert remote.get("/api/v1/options", headers={"X-Forwarded-User": "alice"}).status_code == 401

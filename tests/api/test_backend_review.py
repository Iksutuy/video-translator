"""API regression tests for thumbnails, redaction, probing and Range downloads."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.fakes import FakeBackend
from vidtrans.api.app import create_app
from vidtrans.config import Settings
from vidtrans.domain.errors import DownloadError

YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def make_client(settings: Settings, backend: FakeBackend | None = None, **kwargs) -> TestClient:
    app = create_app(settings, providers=backend or FakeBackend(), **kwargs)
    return TestClient(app)


class _StreamResponse:
    def __init__(
        self,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        chunks: list[bytes] | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = list(chunks or [])
        self.consumed = 0

    def __enter__(self) -> _StreamResponse:
        return self

    def __exit__(self, *exc_info) -> bool:
        return False

    def iter_bytes(self):
        for chunk in self._chunks:
            self.consumed += len(chunk)
            yield chunk


class _SimpleResponse:
    def __init__(self, response: _StreamResponse) -> None:
        self.status_code = response.status_code
        self.headers = response.headers
        self.content = b"".join(response._chunks)
        response.consumed = len(self.content)


class _FakeHttpClient:
    def __init__(self, response: _StreamResponse) -> None:
        self._response = response
        self.kwargs: dict[str, object] = {}

    def __enter__(self) -> _FakeHttpClient:
        return self

    def __exit__(self, *exc_info) -> bool:
        return False

    def stream(self, method: str, url: str) -> _StreamResponse:
        assert method == "GET"
        return self._response

    def get(self, url: str) -> _SimpleResponse:
        return _SimpleResponse(self._response)


def _seed_thumbnail_cache(client: TestClient, task_id: str) -> None:
    task = client.get(f"/api/v1/tasks/{task_id}").json()
    client.app.state.parse_cache[task["source_url"]] = (
        time.monotonic() + 600,
        {"thumbnail_url": "https://cdn.example.com/thumb.jpg"},
    )


def _create_task(client: TestClient) -> str:
    created = client.post("/api/v1/tasks", json={"url": YOUTUBE})
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_thumbnail_proxy_streams_raster_image(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    client = make_client(settings)
    task_id = _create_task(client)
    _seed_thumbnail_cache(client, task_id)
    monkeypatch.setattr("vidtrans.platforms.ssrf.assert_public_url", lambda *a, **k: None)
    response = _StreamResponse(
        200, {"content-type": "image/jpeg; charset=binary"}, [b"abc", b"def"]
    )
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: _FakeHttpClient(response))

    result = client.get(f"/api/v1/thumbnails/{task_id}")

    assert result.status_code == 200, result.text
    assert result.content == b"abcdef"
    assert result.headers["content-type"].startswith("image/jpeg")
    assert response.consumed == 6


def test_thumbnail_proxy_stops_reading_oversized_image(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(settings)
    task_id = _create_task(client)
    _seed_thumbnail_cache(client, task_id)
    monkeypatch.setattr("vidtrans.platforms.ssrf.assert_public_url", lambda *a, **k: None)
    response = _StreamResponse(
        200,
        {"content-type": "image/jpeg"},
        [b"x" * (1024 * 1024) for _ in range(8)],
    )
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: _FakeHttpClient(response))

    result = client.get(f"/api/v1/thumbnails/{task_id}")

    assert result.status_code == 404
    assert response.consumed <= 6 * 1024 * 1024


def test_thumbnail_proxy_rejects_svg_and_oversized_content_length(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(settings)
    task_id = _create_task(client)
    _seed_thumbnail_cache(client, task_id)
    monkeypatch.setattr("vidtrans.platforms.ssrf.assert_public_url", lambda *a, **k: None)

    svg = _StreamResponse(200, {"content-type": "image/svg+xml"}, [b"<svg onload='x()'/>"])
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: _FakeHttpClient(svg))
    assert client.get(f"/api/v1/thumbnails/{task_id}").status_code == 404

    announced = _StreamResponse(
        200,
        {"content-type": "image/jpeg", "content-length": str(50 * 1024 * 1024)},
        [b"tiny"],
    )
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: _FakeHttpClient(announced))
    assert client.get(f"/api/v1/thumbnails/{task_id}").status_code == 404
    assert announced.consumed == 0


class _LeakyBackend(FakeBackend):
    def probe(self, url, cookie_path):
        raise DownloadError("下载失败 sk-api-secret", detail="yt-dlp stderr: sk-api-secret")


def test_api_error_payload_redacts_configured_secrets(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    backend = _LeakyBackend()
    client = make_client(settings, backend)
    client.app.state.settings_service.set_provider(
        "llm", {"api_key": "sk-api-secret", "model": "gpt-test"}
    )

    response = client.post("/api/v1/parse", json={"url": YOUTUBE})

    assert response.status_code == 502
    body = response.json()
    assert body["code"] == "download_error"
    assert "sk-api-secret" not in json.dumps(body, ensure_ascii=False)
    assert "message" in body and "detail" in body


class _SlowProbeBackend(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def probe(self, url, cookie_path):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(0.15)
        try:
            return super().probe(url, cookie_path)
        finally:
            with self.lock:
                self.active -= 1


def test_probe_concurrency_is_bounded(settings: Settings) -> None:
    from vidtrans.api.deps import probe_video

    backend = _SlowProbeBackend()
    client = make_client(settings, backend)
    urls = [f"https://www.youtube.com/watch?v=vid{i:07d}" for i in range(6)]
    barrier = threading.Barrier(len(urls))
    errors: list[BaseException] = []

    def worker(url: str) -> None:
        try:
            barrier.wait(timeout=5)
            probe_video(client.app, url)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(url,)) for url in urls]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert backend.max_active == 2


def _artifact_client(settings: Settings, data: bytes = b"0123456789") -> tuple[TestClient, str]:
    client = make_client(settings)
    task_id = _create_task(client)
    workdir = settings.work_dir / task_id
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "output.mp4").write_bytes(data)
    (workdir / "artifacts.json").write_text(
        json.dumps({"stages": {"render": {"files": {"output": "output.mp4"}, "meta": {}}}}),
        encoding="utf-8",
    )
    return client, task_id


def test_artifact_range_edges(settings: Settings) -> None:
    client, task_id = _artifact_client(settings)
    url = f"/api/v1/tasks/{task_id}/artifacts/output.mp4"

    full = client.get(url)
    assert full.status_code == 200
    assert full.content == b"0123456789"
    assert full.headers["content-length"] == "10"
    assert "content-range" not in full.headers

    suffix = client.get(url, headers={"Range": "bytes=-4"})
    assert suffix.status_code == 206
    assert suffix.content == b"6789"
    assert suffix.headers["content-range"] == "bytes 6-9/10"
    assert suffix.headers["content-length"] == "4"

    open_ended = client.get(url, headers={"Range": "bytes=5-"})
    assert open_ended.status_code == 206
    assert open_ended.content == b"56789"

    clamped = client.get(url, headers={"Range": "bytes=0-999"})
    assert clamped.status_code == 206
    assert clamped.headers["content-range"] == "bytes 0-9/10"

    for header in ("bytes=99-", "bytes=abc", "bytes=-", f"bytes={'9' * 4400}-"):
        invalid = client.get(url, headers={"Range": header})
        assert invalid.status_code == 416, header
        assert invalid.headers["content-range"] == "bytes */10"


def test_artifact_zero_byte_file_has_zero_content_length(settings: Settings) -> None:
    client, task_id = _artifact_client(settings, data=b"")
    url = f"/api/v1/tasks/{task_id}/artifacts/output.mp4"

    response = client.get(url)

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == "0"

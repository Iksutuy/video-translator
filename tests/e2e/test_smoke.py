"""Real-HTTP smoke test with an injected fake provider backend and worker."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet

from tests.fakes import FakeBackend
from vidtrans.api.app import create_app
from vidtrans.config import Settings
from vidtrans.worker import WorkerLoop

YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


class SlowBackend(FakeBackend):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.delay_s = 0.0

    def translate(self, cues, options, on_progress):
        if self.delay_s:
            time.sleep(self.delay_s)
        return super().translate(cues, options, on_progress)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate, timeout_s: float = 15.0, interval_s: float = 0.05):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval_s)
    raise AssertionError("condition timed out")


@pytest.mark.e2e
def test_real_http_worker_flow_and_artifacts(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        worker_poll_interval_s=0.05,
        heartbeat_interval_s=0.05,
    )
    backend = SlowBackend(captions=True)
    app = create_app(settings, providers=backend)
    worker = WorkerLoop(
        settings=settings,
        repository=app.state.repository,
        queue=app.state.queue,
        backend=backend,
        settings_service=app.state.settings_service,
        poll_interval_s=0.05,
        heartbeat_interval_s=0.05,
    )
    stop = threading.Event()
    worker_thread = threading.Thread(target=worker.run_forever, args=(stop,), daemon=True)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    server_thread = threading.Thread(target=server.run, daemon=True)
    worker_thread.start()
    server_thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for(lambda: server.started)
        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            _wait_for(lambda: client.get("/api/v1/health").status_code == 200)

            backend.delay_s = 0.5
            first = client.post("/api/v1/tasks", json={"url": YOUTUBE})
            assert first.status_code == 201, first.text
            first_id = first.json()["id"]
            _wait_for(
                lambda: client.get(f"/api/v1/tasks/{first_id}").json().get("status") == "running"
            )
            cancelled = client.post(f"/api/v1/tasks/{first_id}/cancel")
            assert cancelled.status_code == 200
            _wait_for(
                lambda: client.get(f"/api/v1/tasks/{first_id}").json().get("status") == "cancelled"
            )

            backend.delay_s = 0.0
            second = client.post("/api/v1/tasks", json={"url": YOUTUBE})
            assert second.status_code == 201, second.text
            second_id = second.json()["id"]
            final = _wait_for(
                lambda: (
                    body
                    if (body := client.get(f"/api/v1/tasks/{second_id}").json()).get("status")
                    in {"succeeded", "failed"}
                    else None
                )
            )
            assert final["status"] == "succeeded", final
            names = {item["name"] for item in final["artifacts"]}
            assert {"output.mp4", "translated.srt", "translated.vtt", "source.srt"} <= names
            artifact = client.get(f"/api/v1/tasks/{second_id}/artifacts/output.mp4")
            assert artifact.status_code == 200
            assert artifact.content == b"fake-output"
            ranged = client.get(
                f"/api/v1/tasks/{second_id}/artifacts/output.mp4",
                headers={"Range": "bytes=0-3"},
            )
            assert ranged.status_code == 206
            assert ranged.content == b"fake"
            assert ranged.headers["content-range"].startswith("bytes 0-3/")
            logs = client.get(f"/api/v1/tasks/{second_id}/logs")
            assert logs.status_code == 200 and "任务完成" in logs.text
            missing = client.get(f"/api/v1/tasks/{second_id}/artifacts/../secret.txt")
            assert missing.status_code == 404
    finally:
        stop.set()
        worker_thread.join(timeout=5)
        server.should_exit = True
        server_thread.join(timeout=5)

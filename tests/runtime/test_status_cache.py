"""Environment status cache, single-flight and generation tests."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vidtrans.config import Settings
from vidtrans.runtime import status


@pytest.fixture(autouse=True)
def _clear_status_cache() -> None:
    status.clear_status_cache()
    yield
    status.clear_status_cache()


def _settings(tmp_path: Path, name: str = "data") -> Settings:
    return Settings(data_dir=tmp_path / name, secret_key="test")


def _payload(build_id: int) -> dict[str, Any]:
    return {
        "ok": True,
        "required_ok": True,
        "checked_at": f"2026-12-28T00:00:0{build_id}+00:00",
        "platform": "linux-x64",
        "checks": [{"name": "ffmpeg", "ok": True}],
        "tools": [],
        "models": [],
    }


def _install_counter(
    monkeypatch: pytest.MonkeyPatch, *, counter: list[int] | None = None
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_build(settings: Settings, **kwargs: Any) -> dict[str, Any]:
        calls.append(dict(kwargs))
        return _payload(len(calls))

    monkeypatch.setattr(status, "build_environment_status", fake_build)
    return calls


def test_default_uses_cache_and_force_rebuilds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    calls = _install_counter(monkeypatch)

    first = status.get_environment_status(settings, env={})
    second = status.get_environment_status(settings, env={})

    assert len(calls) == 1
    assert first == second
    assert first is not second

    forced = status.get_environment_status(settings, env={}, force=True)
    assert len(calls) == 2
    assert forced["checked_at"] == _payload(2)["checked_at"]
    assert first["checked_at"] == _payload(1)["checked_at"]

    cached = status.get_environment_status(settings, env={})
    assert len(calls) == 2
    assert cached == forced
    assert cached is not forced


def test_cache_returns_copies_isolated_from_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _install_counter(monkeypatch)

    first = status.get_environment_status(settings, env={})
    first["ok"] = False
    first["checks"].append({"name": "mutated"})

    again = status.get_environment_status(settings, env={})

    assert again["ok"] is True
    assert again["checks"] == [{"name": "ffmpeg", "ok": True}]
    assert status.status_cache_info()["entries"] == 1


def test_cache_key_includes_data_path_and_relevant_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_a = _settings(tmp_path, "a")
    settings_b = _settings(tmp_path, "b")
    calls = _install_counter(monkeypatch)

    status.get_environment_status(settings_a, env={})
    status.get_environment_status(settings_b, env={})
    status.get_environment_status(
        settings_a, env={"VIDTRANS_FFMPEG": "/opt/ffmpeg-a"}
    )
    status.get_environment_status(
        settings_a, env={"VIDTRANS_FFMPEG": "/opt/ffmpeg-b"}
    )

    assert len(calls) == 4
    assert status.status_cache_info()["entries"] == 4


def test_cache_ttl_expires(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    calls = _install_counter(monkeypatch)
    clock = [100.0]
    monkeypatch.setattr(status, "STATUS_CACHE_TTL_S", 10.0)
    monkeypatch.setattr(status, "_CLOCK", lambda: clock[0])

    status.get_environment_status(settings, env={})
    clock[0] = 109.0
    status.get_environment_status(settings, env={})
    assert len(calls) == 1

    clock[0] = 111.0
    status.get_environment_status(settings, env={})
    assert len(calls) == 2


def test_exceptions_are_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    attempts = {"count": 0}

    def flaky_build(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("probe exploded")
        return _payload(attempts["count"])

    monkeypatch.setattr(status, "build_environment_status", flaky_build)

    with pytest.raises(RuntimeError, match="probe exploded"):
        status.get_environment_status(settings, env={})
    info = status.status_cache_info()
    assert info["entries"] == 0
    assert info["in_flight"] == 0

    recovered = status.get_environment_status(settings, env={})
    assert recovered == _payload(2)
    assert attempts["count"] == 2

    status.get_environment_status(settings, env={})
    assert attempts["count"] == 2
    assert status.status_cache_info()["entries"] == 1


def test_concurrent_requests_single_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    started = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    calls: list[int] = []

    def slow_build(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        with lock:
            calls.append(1)
            index = len(calls)
        if index == 1:
            started.set()
            assert release.wait(timeout=5.0)
        return _payload(index)

    monkeypatch.setattr(status, "build_environment_status", slow_build)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(status.get_environment_status(settings, env={}))
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    first = threading.Thread(target=worker)
    first.start()
    assert started.wait(timeout=5.0)
    second = threading.Thread(target=worker)
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(timeout=5.0)
    second.join(timeout=5.0)

    assert not errors
    assert len(results) == 2
    assert results[0] == results[1]
    assert results[0] is not results[1]
    assert len(calls) == 1
    assert status.status_cache_info()["entries"] == 1
    assert status.status_cache_info()["in_flight"] == 0


def test_invalidation_prevents_stale_build_write_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    started = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    calls: list[int] = []

    def blocking_build(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        with lock:
            calls.append(1)
            index = len(calls)
        if index == 1:
            started.set()
            assert release.wait(timeout=5.0)
            return _payload(1)
        return _payload(index)

    monkeypatch.setattr(status, "build_environment_status", blocking_build)
    results: list[dict[str, Any]] = []

    def worker() -> None:
        results.append(status.get_environment_status(settings, env={}))

    thread = threading.Thread(target=worker)
    thread.start()
    assert started.wait(timeout=5.0)
    generation = status.invalidate_status_cache()
    assert generation >= 1
    assert status.status_cache_info()["entries"] == 0
    release.set()
    thread.join(timeout=5.0)

    assert results == [_payload(1)]
    assert status.status_cache_info()["entries"] == 0

    fresh = status.get_environment_status(settings, env={})
    assert len(calls) == 2
    assert fresh == _payload(2)
    assert status.status_cache_info()["entries"] == 1


def test_invalidate_clears_cache_and_bumps_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    calls = _install_counter(monkeypatch)

    status.get_environment_status(settings, env={})
    before = status.status_cache_info()["generation"]
    status.invalidate_status_cache()
    info = status.status_cache_info()
    assert info["entries"] == 0
    assert info["generation"] == before + 1

    status.get_environment_status(settings, env={})
    assert len(calls) == 2


def test_cache_is_bounded_lru(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    calls = _install_counter(monkeypatch)
    monkeypatch.setattr(status, "STATUS_CACHE_MAX_ENTRIES", 2)

    status.get_environment_status(settings, env={"VIDTRANS_FFMPEG": "a"})
    status.get_environment_status(settings, env={"VIDTRANS_FFMPEG": "b"})
    status.get_environment_status(settings, env={"VIDTRANS_FFMPEG": "c"})

    assert len(calls) == 3
    assert status.status_cache_info()["entries"] == 2

    status.get_environment_status(settings, env={"VIDTRANS_FFMPEG": "a"})
    assert len(calls) == 4
    assert status.status_cache_info()["entries"] == 2

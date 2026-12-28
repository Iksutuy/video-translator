"""Local faster-whisper model management tests (Hugging Face mocked)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from filelock import FileLock

from vidtrans.config import Settings
from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog, models

MODEL_BINARY = b"fake-model-weights" * 64
CONFIG_BYTES = b'{"model": "tiny"}'
MODEL_BUSY_MESSAGE = "模型正在使用或被其他任务占用，请稍后重试"


def _patch_tiny(monkeypatch: pytest.MonkeyPatch, *, binary: bytes = MODEL_BINARY) -> catalog.WhisperModelSpec:
    spec = dataclasses.replace(
        catalog.WHISPER_MODELS["tiny"],
        revision="testrev1234",
        size_bytes=len(binary) + len(CONFIG_BYTES),
        lfs_sha256={"model.bin": hashlib.sha256(binary).hexdigest()},
    )
    monkeypatch.setitem(catalog.WHISPER_MODELS, "tiny", spec)
    return spec


class FakeSnapshot:
    """Mock huggingface_hub.snapshot_download writing files into local_dir."""

    def __init__(
        self,
        *,
        binary: bytes = MODEL_BINARY,
        fail: Exception | None = None,
    ) -> None:
        self.binary = binary
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def __call__(self, repo_id: str, *, revision: str, local_dir: str | Path, **kwargs: Any) -> str:
        self.calls.append(
            {"repo_id": repo_id, "revision": revision, "local_dir": str(local_dir), "kwargs": kwargs}
        )
        if self.fail is not None:
            raise self.fail
        target = Path(local_dir)
        target.mkdir(parents=True, exist_ok=True)
        (target / "model.bin").write_bytes(self.binary)
        (target / "config.json").write_bytes(CONFIG_BYTES)
        return str(target)


def _settings(settings: Settings) -> Settings:
    settings.ensure_dirs()
    return settings


def test_list_models_reports_catalog_entries(settings: Settings) -> None:
    entries = models.list_models(settings)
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
    keys = {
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
    }
    for entry in entries:
        assert set(entry) == keys
        assert entry["installed"] is False
        assert entry["size_bytes"] == 0
        assert entry["download_bytes"] > 0
        assert entry["installed_at"] is None
        assert entry["kind"] in {
            "whisper",
            "sherpa_x_asr",
            "sherpa_sense_voice",
            "sherpa_qwen3_asr",
        }
        assert isinstance(entry["languages"], list)
        assert entry["languages"]
        assert entry["license"]
        assert entry["notes"]
        if entry["kind"] == "whisper":
            assert len(entry["revision"]) == 40
        else:
            assert entry["revision"] in {"2026-06-03", "2025-09-09", "2026-03-25"}

    by_name = {entry["name"]: entry for entry in entries}
    assert by_name["x-asr-zh-en"]["kind"] == "sherpa_x_asr"
    assert by_name["x-asr-zh-en"]["languages"] == ["zh", "en"]
    assert by_name["sensevoice-small"]["kind"] == "sherpa_sense_voice"
    assert by_name["sensevoice-small"]["languages"] == ["zh", "en", "ja", "ko", "yue"]
    assert by_name["qwen3-asr-0.6b"]["kind"] == "sherpa_qwen3_asr"
    assert by_name["qwen3-asr-0.6b"]["languages"] == ["多语言（52 种）"]
    assert by_name["tiny"]["languages"] == ["多语言"]
    assert by_name["large-v3-turbo"]["revision"] == (
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
    )


def test_download_model_uses_pinned_revision_and_writes_complete_marker(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot()

    result = models.download_model(settings, "tiny", snapshot_download_fn=snapshot)

    expected = settings.models_dir / "whisper" / "tiny" / spec.revision
    assert result == expected
    assert snapshot.calls[0]["repo_id"] == "Systran/faster-whisper-tiny"
    assert snapshot.calls[0]["revision"] == spec.revision
    staging = Path(snapshot.calls[0]["local_dir"])
    assert staging.name.startswith(".staging-")
    assert staging != expected
    assert not staging.exists()
    assert (expected / "model.bin").read_bytes() == MODEL_BINARY
    marker = json.loads((expected / ".complete.json").read_text(encoding="utf-8"))
    assert marker["name"] == "tiny"
    assert marker["revision"] == spec.revision
    assert marker["repo_id"] == spec.repo_id
    assert marker["files"]["model.bin"] == hashlib.sha256(MODEL_BINARY).hexdigest()
    assert marker["size_bytes"] == len(MODEL_BINARY) + len(CONFIG_BYTES)
    assert marker["installed_at"]

    entries = {entry["name"]: entry for entry in models.list_models(settings)}
    assert entries["tiny"]["installed"] is True
    assert entries["tiny"]["size_bytes"] == len(MODEL_BINARY) + len(CONFIG_BYTES)
    assert entries["tiny"]["revision"] == spec.revision
    assert entries["tiny"]["installed_at"] == marker["installed_at"]
    assert models.local_model_path(settings, "tiny") == expected
    assert list((expected.parent).glob(".staging-*")) == []


def test_download_model_is_idempotent_when_complete(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot()
    first = models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    second = models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    assert first == second
    assert len(snapshot.calls) == 1


def test_download_model_hash_mismatch_cleans_up(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot(binary=b"tampered")
    with pytest.raises(DownloadError, match="SHA-256"):
        models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    target = settings.models_dir / "whisper" / "tiny" / spec.revision
    assert not target.exists()
    assert not (target / ".complete.json").exists()
    assert list((settings.models_dir / "whisper" / "tiny").glob(".staging-*")) == []
    assert models.local_model_path(settings, "tiny") is None
    entries = {entry["name"]: entry for entry in models.list_models(settings)}
    assert entries["tiny"]["installed"] is False


def test_download_model_wraps_snapshot_errors(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot(fail=RuntimeError("network down"))
    with pytest.raises(DownloadError, match="network down"):
        models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    assert not (settings.models_dir / "whisper" / "tiny" / spec.revision).exists()
    assert list((settings.models_dir / "whisper" / "tiny").glob(".staging-*")) == []


def test_delete_model_and_path_lookup(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)
    models.download_model(settings, "tiny", snapshot_download_fn=FakeSnapshot())
    target = settings.models_dir / "whisper" / "tiny" / spec.revision
    assert models.local_model_path(settings, "tiny") == target

    models.delete_model(settings, "tiny")
    assert not target.exists()
    assert not target.parent.exists()
    assert models.local_model_path(settings, "tiny") is None
    entries = {entry["name"]: entry for entry in models.list_models(settings)}
    assert entries["tiny"]["installed"] is False
    with pytest.raises(NotFoundError):
        models.delete_model(settings, "tiny")


def test_local_model_path_requires_complete_marker(settings: Settings) -> None:
    settings.ensure_dirs()
    spec = catalog.WHISPER_MODELS["small"]
    target = settings.models_dir / "whisper" / "small" / spec.revision
    target.mkdir(parents=True)
    (target / "model.bin").write_bytes(b"partial")
    assert models.local_model_path(settings, "small") is None
    entries = {entry["name"]: entry for entry in models.list_models(settings)}
    assert entries["small"]["installed"] is False


def test_model_name_validation(settings: Settings) -> None:
    assert models.local_model_path(settings, "../evil") is None
    assert models.local_model_path(settings, "turbo") is None
    with pytest.raises(ValidationError):
        models.download_model(settings, "../evil", snapshot_download_fn=FakeSnapshot())
    with pytest.raises(ValidationError):
        models.delete_model(settings, "turbo")
    assert not (settings.models_dir / "whisper").exists() or list(
        (settings.models_dir / "whisper").iterdir()
    ) == []


def test_model_lease_blocks_download_delete_and_nested_lease(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot()
    models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    target = settings.models_dir / "whisper" / "tiny" / spec.revision
    lock_path = models.model_lock_path(settings, "tiny")
    assert lock_path == settings.data_path / "models" / ".locks" / "tiny.lock"

    with models.model_lease(settings, "tiny"):
        assert lock_path.exists()
        with pytest.raises(ValidationError, match="正在使用"):
            models.delete_model(settings, "tiny")
        with pytest.raises(ValidationError, match="正在使用"):
            models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
        with pytest.raises(ValidationError, match="正在使用"), models.model_lease(settings, "tiny"):
            pass

    assert target.exists()
    assert models.installed_model_path(settings, "tiny") == target
    models.delete_model(settings, "tiny")
    assert not target.exists()
    assert models.installed_model_path(settings, "tiny") is None
    assert lock_path.exists()


def test_model_lease_releases_on_exception(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_tiny(monkeypatch)
    with pytest.raises(RuntimeError, match="boom"), models.model_lease(settings, "tiny"):
        raise RuntimeError("boom")
    models.download_model(settings, "tiny", snapshot_download_fn=FakeSnapshot())
    assert models.installed_model_path(settings, "tiny") is not None


def test_model_lease_rejects_unknown_model(settings: Settings) -> None:
    with pytest.raises(ValidationError), models.model_lease(settings, "turbo"):
        pass
    assert not (settings.data_path / "models" / ".locks").exists()


def test_concurrent_download_same_model_only_downloads_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)

    class BlockingSnapshot(FakeSnapshot):
        def __init__(self) -> None:
            super().__init__()
            self.started = threading.Event()
            self.release = threading.Event()

        def __call__(
            self, repo_id: str, *, revision: str, local_dir: str | Path, **kwargs: Any
        ) -> str:
            self.started.set()
            if not self.release.wait(5):
                raise RuntimeError("snapshot was not released")
            return super().__call__(repo_id, revision=revision, local_dir=local_dir, **kwargs)

    snapshot = BlockingSnapshot()
    results: list[Path] = []
    failures: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(models.download_model(settings, "tiny", snapshot_download_fn=snapshot))
        except BaseException as exc:  # noqa: BLE001 - surfaced in assertions
            failures.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert snapshot.started.wait(5)
        with pytest.raises(ValidationError, match="正在使用"):
            models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    finally:
        snapshot.release.set()
        thread.join(5)

    assert not thread.is_alive()
    assert failures == []
    assert len(snapshot.calls) == 1
    assert results == [settings.models_dir / "whisper" / "tiny" / spec.revision]
    assert models.installed_model_path(settings, "tiny") == results[0]


def test_model_lock_contention_with_external_file_lock(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_tiny(monkeypatch)
    lock_path = models.model_lock_path(settings, "tiny")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    outer = FileLock(str(lock_path))
    outer.acquire(timeout=0)
    try:
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE):
            models.download_model(settings, "tiny", snapshot_download_fn=FakeSnapshot())
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE):
            models.delete_model(settings, "tiny")
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE), models.model_lease(settings, "tiny"):
            pass
    finally:
        outer.release()

    models.download_model(settings, "tiny", snapshot_download_fn=FakeSnapshot())
    assert models.installed_model_path(settings, "tiny") is not None
    models.delete_model(settings, "tiny")
    assert lock_path.exists()


def test_model_lease_blocks_another_process(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_tiny(monkeypatch)
    lock_path = models.model_lock_path(settings, "tiny")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "import sys\n"
        "from filelock import FileLock\n"
        "lock = FileLock(sys.argv[1])\n"
        "lock.acquire()\n"
        "print('locked', flush=True)\n"
        "sys.stdin.readline()\n"
        "lock.release()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script, str(lock_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        line = proc.stdout.readline().strip()
        assert line == "locked", line
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE), models.model_lease(settings, "tiny"):
            pass
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE):
            models.delete_model(settings, "tiny")
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.write("done\n")
                proc.stdin.flush()
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    with models.model_lease(settings, "tiny"):
        pass
    assert lock_path.exists()


def test_download_cleans_stale_staging_and_backup_entries(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot()
    target = settings.models_dir / "whisper" / "tiny" / spec.revision
    name_dir = target.parent

    stale_staging = name_dir / ".staging-old-123"
    stale_staging.mkdir(parents=True)
    (stale_staging / "partial.bin").write_bytes(b"partial")
    stale_file = name_dir / ".staging-older-file"
    stale_file.write_bytes(b"partial")
    stale_old = name_dir / f".old-{spec.revision}-deadbeef"
    stale_old.mkdir()
    (stale_old / "model.bin").write_bytes(b"old")
    stale_deleting = settings.models_dir / "whisper" / ".deleting-tiny-dead"
    stale_deleting.mkdir()
    (stale_deleting / "x").write_bytes(b"x")

    other_staging = settings.models_dir / "whisper" / "small" / ".staging-keep"
    other_staging.mkdir(parents=True)
    (other_staging / "keep").write_bytes(b"keep")
    other_deleting = settings.models_dir / "whisper" / ".deleting-small-keep"
    other_deleting.mkdir()

    result = models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    assert result == target
    assert not stale_staging.exists()
    assert not stale_file.exists()
    assert not stale_old.exists()
    assert not stale_deleting.exists()
    assert other_staging.exists() and (other_staging / "keep").exists()
    assert other_deleting.exists()
    assert list(name_dir.glob(".staging-*")) == []
    assert list(name_dir.glob(".old-*")) == []


def test_download_cleans_stale_staging_when_already_complete(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_tiny(monkeypatch)
    snapshot = FakeSnapshot()
    target = models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    stale = target.parent / ".staging-stale"
    stale.mkdir()
    (stale / "partial.bin").write_bytes(b"partial")

    again = models.download_model(settings, "tiny", snapshot_download_fn=snapshot)
    assert again == target
    assert not stale.exists()
    assert len(snapshot.calls) == 1


def test_delete_cleans_stale_deleting_entries(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_tiny(monkeypatch)
    models.download_model(settings, "tiny", snapshot_download_fn=FakeSnapshot())
    stale = settings.models_dir / "whisper" / ".deleting-tiny-dead"
    stale.mkdir()
    (stale / "x").write_bytes(b"x")

    models.delete_model(settings, "tiny")

    assert not stale.exists()
    assert not (settings.models_dir / "whisper" / "tiny").exists()

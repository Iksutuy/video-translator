"""Local faster-whisper model management tests (Hugging Face mocked)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from vidtrans.config import Settings
from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog, models

MODEL_BINARY = b"fake-model-weights" * 64
CONFIG_BYTES = b'{"model": "tiny"}'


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
    assert [entry["name"] for entry in entries] == ["tiny", "base", "small", "medium", "large-v3"]
    keys = {
        "name",
        "label",
        "installed",
        "size_bytes",
        "download_bytes",
        "revision",
        "installed_at",
    }
    for entry in entries:
        assert set(entry) == keys
        assert entry["installed"] is False
        assert entry["size_bytes"] == 0
        assert entry["download_bytes"] > 0
        assert entry["installed_at"] is None
        assert len(entry["revision"]) == 40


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

"""Sherpa ASR archive download, safe extraction and install tests (HTTP mocked)."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import tarfile
from typing import Any

import httpx
import pytest

from vidtrans.config import Settings
from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog, models

MODEL_BUSY_MESSAGE = "模型正在使用或被其他任务占用，请稍后重试"
SENSEVOICE_FILES = {
    "model.int8.onnx": b"fake-sensevoice-weights",
    "tokens.txt": b"tokens",
}
X_ASR_FILES = {
    "encoder-epoch-99-avg-1.int8.onnx": b"fake-encoder",
    "decoder-epoch-99-avg-1.onnx": b"fake-decoder",
    "joiner-epoch-99-avg-1.int8.onnx": b"fake-joiner",
    "tokens.txt": b"tokens",
}
QWEN3_FILES = {
    "conv_frontend.onnx": b"fake-frontend",
    "encoder.int8.onnx": b"fake-encoder",
    "decoder.int8.onnx": b"fake-decoder",
    "tokenizer/vocab.json": b"{}",
    "tokenizer/merges.txt": b"",
}


def _add_bytes(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    """Add one regular-file member to a tar archive."""
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o644
    archive.addfile(info, io.BytesIO(data))


def _build_tar(
    files: dict[str, bytes],
    *,
    root: str = "pkg",
    extra: list[tuple[tarfile.TarInfo, bytes | None]] | None = None,
) -> bytes:
    """Build a deterministic ``.tar.bz2`` archive with a top-level directory."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as archive:
        if root:
            directory = tarfile.TarInfo(root)
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o755
            archive.addfile(directory)
        for relative, data in files.items():
            name = f"{root}/{relative}" if root else relative
            _add_bytes(archive, name, data)
        for info, data in extra or []:
            archive.addfile(info, io.BytesIO(data) if data is not None else None)
    return buffer.getvalue()


def _patch_sherpa_model(
    monkeypatch: pytest.MonkeyPatch,
    archive: bytes,
    *,
    name: str = "sensevoice-small",
    **overrides: Any,
) -> catalog.SherpaModelSpec:
    """Point one catalog entry at a test archive/hash for offline downloads."""
    base = catalog.SHERPA_MODELS[name]
    values: dict[str, Any] = {
        "size_bytes": len(archive),
        "sha256": hashlib.sha256(archive).hexdigest(),
    }
    values.update(overrides)
    spec = dataclasses.replace(base, **values)
    monkeypatch.setitem(catalog.SHERPA_MODELS, name, spec)
    return spec


def _mock_client(
    payload: bytes,
    *,
    requests: list[httpx.Request] | None = None,
    redirect: bool = True,
    forbidden_host: bool = False,
) -> httpx.Client:
    """Return an httpx client that answers download requests offline."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert not forbidden_host, f"unexpected request to {request.url}"
        if requests is not None:
            requests.append(request)
        if redirect and request.url.host == "github.com":
            return httpx.Response(
                302,
                headers={"Location": "https://release-assets.githubusercontent.com/model.tar.bz2"},
            )
        return httpx.Response(200, content=payload)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_download_sherpa_model_verifies_extracts_and_writes_marker(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {**SENSEVOICE_FILES, "extra/readme.txt": b"hello"}
    archive = _build_tar(files)
    spec = _patch_sherpa_model(monkeypatch, archive)
    requests: list[httpx.Request] = []

    with _mock_client(archive, requests=requests) as client:
        target = models.download_model(settings, "sensevoice-small", client=client)
        expected = settings.models_dir / "asr" / "sensevoice-small" / spec.version
        assert target == expected
        assert (expected / "model.int8.onnx").read_bytes() == SENSEVOICE_FILES["model.int8.onnx"]
        assert (expected / "tokens.txt").read_bytes() == b"tokens"
        assert not (expected / "pkg").exists()
        assert [request.url.host for request in requests] == [
            "github.com",
            "release-assets.githubusercontent.com",
        ]
        assert list(expected.parent.glob(".staging-*")) == []

        marker = json.loads((expected / ".complete.json").read_text(encoding="utf-8"))
        assert marker["name"] == "sensevoice-small"
        assert marker["version"] == spec.version
        assert marker["sha256"] == spec.sha256
        assert marker["kind"] == "sherpa_sense_voice"
        assert marker["installed_at"]
        assert marker["size_bytes"] == sum(len(data) for data in files.values())

        assert models.installed_model_path(settings, "sensevoice-small") == expected
        assert models.local_model_path(settings, "sensevoice-small") == expected
        entries = {entry["name"]: entry for entry in models.list_models(settings)}
        entry = entries["sensevoice-small"]
        assert entry["installed"] is True
        assert entry["kind"] == "sherpa_sense_voice"
        assert entry["revision"] == spec.version
        assert entry["download_bytes"] == len(archive)
        assert entry["size_bytes"] == marker["size_bytes"]
        assert entry["installed_at"] == marker["installed_at"]
        assert entry["languages"] == ["zh", "en", "ja", "ko", "yue"]
        assert entry["license"] == spec.license
        assert entry["notes"] == spec.notes

        count = len(requests)
        again = models.download_model(settings, "sensevoice-small", client=client)
        assert again == expected
        assert len(requests) == count


@pytest.mark.parametrize(
    ("name", "files"),
    [
        ("x-asr-zh-en", X_ASR_FILES),
        ("sensevoice-small", SENSEVOICE_FILES),
        ("qwen3-asr-0.6b", QWEN3_FILES),
    ],
)
def test_download_sherpa_model_matches_required_file_globs(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    files: dict[str, bytes],
) -> None:
    archive = _build_tar(files)
    spec = _patch_sherpa_model(monkeypatch, archive, name=name)
    with _mock_client(archive) as client:
        target = models.download_model(settings, name, client=client)
    expected = settings.models_dir / "asr" / spec.name / spec.version
    assert target == expected
    for relative in files:
        assert (expected / relative).is_file()
    assert models.installed_model_path(settings, name) == expected


def test_download_sherpa_model_rejects_hash_and_size_mismatches(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar(SENSEVOICE_FILES)
    _patch_sherpa_model(monkeypatch, archive, sha256="0" * 64)
    with _mock_client(archive) as client, pytest.raises(DownloadError, match="SHA-256"):
        models.download_model(settings, "sensevoice-small", client=client)
    name_dir = settings.models_dir / "asr" / "sensevoice-small"
    assert list(name_dir.glob(".staging-*")) == []
    assert models.installed_model_path(settings, "sensevoice-small") is None

    spec = _patch_sherpa_model(monkeypatch, archive, size_bytes=len(archive) + 1)
    with _mock_client(archive) as client, pytest.raises(DownloadError, match="size"):
        models.download_model(settings, "sensevoice-small", client=client)
    assert not (name_dir / spec.version).exists()
    assert list(name_dir.glob(".staging-*")) == []


def test_download_sherpa_model_rejects_disallowed_host(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar(SENSEVOICE_FILES)
    _patch_sherpa_model(monkeypatch, archive, url="https://evil.example/model.tar.bz2")
    with _mock_client(archive, forbidden_host=True) as client, pytest.raises(DownloadError, match="host not allowed"):
        models.download_model(settings, "sensevoice-small", client=client)
    assert not (settings.models_dir / "asr" / "sensevoice-small").exists()


def test_download_sherpa_model_rejects_missing_required_files(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar({"tokens.txt": b"tokens"})
    spec = _patch_sherpa_model(
        monkeypatch,
        archive,
        required_files=("model.int8.onnx", "tokens.txt"),
    )
    with _mock_client(archive) as client, pytest.raises(DownloadError, match="模型文件缺失"):
        models.download_model(settings, "sensevoice-small", client=client)
    name_dir = settings.models_dir / "asr" / "sensevoice-small"
    assert not (name_dir / spec.version).exists()
    assert list(name_dir.glob(".staging-*")) == []


def test_safe_extraction_rejects_unsafe_tar_members(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    absolute_name = str(settings.data_path / "escape-abs.txt")
    absolute = tarfile.TarInfo(absolute_name)
    absolute.size = 4

    traversal = tarfile.TarInfo("pkg/../../escape-traversal.txt")
    traversal.size = 4

    def _link(kind: bytes, name: str, target: str) -> tarfile.TarInfo:
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = target
        info.size = 0
        return info

    device = tarfile.TarInfo("pkg/device")
    device.type = tarfile.CHRTYPE
    device.devmajor = 1
    device.devminor = 3

    fifo = tarfile.TarInfo("pkg/fifo")
    fifo.type = tarfile.FIFOTYPE

    cases: list[tuple[str, tarfile.TarInfo, bytes | None]] = [
        ("absolute", absolute, b"evil"),
        ("traversal", traversal, b"evil"),
        ("symlink", _link(tarfile.SYMTYPE, "pkg/symlink", "/etc/passwd"), None),
        ("hardlink", _link(tarfile.LNKTYPE, "pkg/hardlink", "pkg/tokens.txt"), None),
        ("device", device, None),
        ("fifo", fifo, None),
    ]
    for label, info, data in cases:
        archive = _build_tar(SENSEVOICE_FILES, extra=[(info, data)])
        spec = _patch_sherpa_model(monkeypatch, archive)
        with _mock_client(archive) as client, pytest.raises(DownloadError, match="模型归档"):
            models.download_model(settings, "sensevoice-small", client=client)
        name_dir = settings.models_dir / "asr" / "sensevoice-small"
        assert not (name_dir / spec.version).exists(), label
        assert list(name_dir.glob(".staging-*")) == [], label
        assert not (settings.data_path / "escape-abs.txt").exists(), label
        assert list(settings.models_dir.rglob("escape-traversal.txt")) == [], label


def test_safe_extraction_enforces_size_and_member_limits(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar(SENSEVOICE_FILES)
    _patch_sherpa_model(monkeypatch, archive)
    name_dir = settings.models_dir / "asr" / "sensevoice-small"
    with monkeypatch.context() as scoped:
        scoped.setattr(models, "_MAX_ARCHIVE_TOTAL_BYTES", 4)
        with _mock_client(archive) as client, pytest.raises(DownloadError, match="超过限制"):
            models.download_model(settings, "sensevoice-small", client=client)
    assert list(name_dir.glob(".staging-*")) == []

    with monkeypatch.context() as scoped:
        scoped.setattr(models, "_MAX_ARCHIVE_MEMBERS", 1)
        with _mock_client(archive) as client, pytest.raises(DownloadError, match="超过限制"):
            models.download_model(settings, "sensevoice-small", client=client)
    assert list(name_dir.glob(".staging-*")) == []


def test_delete_sherpa_model_respects_lease_and_removes_files(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar(SENSEVOICE_FILES)
    spec = _patch_sherpa_model(monkeypatch, archive)
    with _mock_client(archive) as client:
        target = models.download_model(settings, "sensevoice-small", client=client)
    expected = settings.models_dir / "asr" / "sensevoice-small" / spec.version
    assert target == expected
    lock_path = models.model_lock_path(settings, "sensevoice-small")

    with models.model_lease(settings, "sensevoice-small"):
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE):
            models.delete_model(settings, "sensevoice-small")
        with pytest.raises(ValidationError, match=MODEL_BUSY_MESSAGE), models.model_lease(settings, "sensevoice-small"):
            pass

    models.delete_model(settings, "sensevoice-small")
    assert not expected.exists()
    assert not expected.parent.exists()
    assert models.installed_model_path(settings, "sensevoice-small") is None
    assert lock_path.exists()
    with pytest.raises(NotFoundError):
        models.delete_model(settings, "sensevoice-small")


def test_sherpa_model_paths_reject_unknown_names(settings: Settings) -> None:
    assert models.installed_model_path(settings, "unknown") is None
    assert models.local_model_path(settings, "unknown") is None
    with pytest.raises(ValidationError):
        models.delete_model(settings, "unknown")
    with pytest.raises(ValidationError), models.model_lease(settings, "unknown"):
        pass
    assert not (settings.models_dir / "asr").exists() or list(
        (settings.models_dir / "asr").iterdir()
    ) == []


def test_sherpa_download_cleans_stale_entries_for_own_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar(SENSEVOICE_FILES)
    spec = _patch_sherpa_model(monkeypatch, archive)
    name_dir = settings.models_dir / "asr" / "sensevoice-small"
    stale_staging = name_dir / ".staging-old"
    stale_staging.mkdir(parents=True)
    (stale_staging / "partial.bin").write_bytes(b"partial")
    stale_old = name_dir / f".old-{spec.version}-dead"
    stale_old.mkdir()
    (stale_old / "model.int8.onnx").write_bytes(b"old")
    stale_deleting = settings.models_dir / "asr" / ".deleting-sensevoice-small-dead"
    stale_deleting.mkdir()
    (stale_deleting / "x").write_bytes(b"x")

    other_staging = settings.models_dir / "asr" / "qwen3-asr-0.6b" / ".staging-keep"
    other_staging.mkdir(parents=True)
    (other_staging / "keep").write_bytes(b"keep")
    other_deleting = settings.models_dir / "asr" / ".deleting-qwen3-asr-0.6b-keep"
    other_deleting.mkdir()

    with _mock_client(archive) as client:
        target = models.download_model(settings, "sensevoice-small", client=client)
    expected = settings.models_dir / "asr" / "sensevoice-small" / spec.version
    assert target == expected
    assert not stale_staging.exists()
    assert not stale_old.exists()
    assert not stale_deleting.exists()
    assert other_staging.exists() and (other_staging / "keep").exists()
    assert other_deleting.exists()
    assert list(name_dir.glob(".staging-*")) == []
    assert list(name_dir.glob(".old-*")) == []


def test_qwen3_requires_non_empty_tokenizer_directory(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {key: value for key, value in QWEN3_FILES.items() if not key.startswith("tokenizer/")}
    tokenizer_dir = tarfile.TarInfo("pkg/tokenizer")
    tokenizer_dir.type = tarfile.DIRTYPE
    tokenizer_dir.mode = 0o755
    archive = _build_tar(files, extra=[(tokenizer_dir, None)])
    spec = _patch_sherpa_model(monkeypatch, archive, name="qwen3-asr-0.6b")

    with _mock_client(archive) as client, pytest.raises(DownloadError, match="tokenizer/"):
        models.download_model(settings, "qwen3-asr-0.6b", client=client)
    name_dir = settings.models_dir / "asr" / "qwen3-asr-0.6b"
    assert not (name_dir / spec.version).exists()
    assert list(name_dir.glob(".staging-*")) == []


def test_installed_qwen3_requires_files_in_tokenizer_directory(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _build_tar(QWEN3_FILES)
    spec = _patch_sherpa_model(monkeypatch, archive, name="qwen3-asr-0.6b")
    with _mock_client(archive) as client:
        target = models.download_model(settings, "qwen3-asr-0.6b", client=client)
    assert target == settings.models_dir / "asr" / "qwen3-asr-0.6b" / spec.version
    assert models.installed_model_path(settings, "qwen3-asr-0.6b") == target

    for path in (target / "tokenizer").iterdir():
        path.unlink()
    assert (target / "tokenizer").is_dir()
    assert models.installed_model_path(settings, "qwen3-asr-0.6b") is None

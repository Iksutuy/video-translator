"""Local faster-whisper model management (pinned Hugging Face snapshots).

Models are stored at ``<data>/models/whisper/<name>/<revision>/``.  Downloads
run through ``huggingface_hub.snapshot_download`` into a staging directory,
are verified against the pinned LFS SHA-256 digests, marked complete with
``.complete.json`` and then atomically moved into place.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog

if TYPE_CHECKING:
    from vidtrans.config import Settings

COMPLETE_MARKER = ".complete.json"
_CHUNK_SIZE = 1024 * 1024

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _model_lock(data_path: Path, name: str) -> threading.RLock:
    """Return the lock serializing operations for one model directory."""

    key = f"{Path(data_path).resolve()}|{name}"
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock


def _validate_model(name: str) -> catalog.WhisperModelSpec:
    """Return the catalog spec for an exact model name or raise."""

    spec = catalog.get_whisper_model(name)
    if spec is None:
        raise ValidationError(f"未知的本地语音模型: {name}")
    return spec


def models_root(settings: Settings) -> Path:
    """Return the root directory holding managed Whisper models."""

    return Path(settings.data_path) / "models" / "whisper"


def model_install_dir(settings: Settings, name: str, revision: str) -> Path:
    """Return the install path for a specific model revision."""

    return models_root(settings) / name / revision


def _marker_path(target: Path) -> Path:
    """Return the completion marker path inside a model directory."""

    return target / COMPLETE_MARKER


def _read_marker(target: Path) -> dict[str, Any] | None:
    """Read a completion marker, returning ``None`` when absent/corrupt."""

    try:
        raw = json.loads(_marker_path(target).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _hash_file(path: Path) -> str:
    """Compute the SHA-256 hex digest of a file by streaming it."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_files(target: Path, spec: catalog.WhisperModelSpec) -> dict[str, str]:
    """Verify pinned LFS SHA-256 digests for files present in ``target``.

    Returns:
        Mapping of relative filename to verified SHA-256 hex digest.

    Raises:
        DownloadError: A required file is missing or its digest mismatches.
    """

    verified: dict[str, str] = {}
    for relative, expected in spec.lfs_sha256.items():
        path = target / relative
        if not path.is_file():
            raise DownloadError(f"模型文件缺失: {relative}")
        actual = _hash_file(path)
        if actual.lower() != expected.lower():
            raise DownloadError(
                f"模型文件 SHA-256 校验失败: {relative} (expected {expected}, got {actual})"
            )
        verified[relative] = actual
    return verified


def _is_complete(target: Path, spec: catalog.WhisperModelSpec) -> bool:
    """Return whether ``target`` has a matching completion marker and files."""

    marker = _read_marker(target)
    if marker is None:
        return False
    if marker.get("name") != spec.name or marker.get("revision") != spec.revision:
        return False
    return all((target / relative).is_file() for relative in spec.lfs_sha256)


def _directory_size(path: Path) -> int:
    """Return the total size of all regular files below ``path``."""

    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _replace_directory(staging: Path, target: Path) -> None:
    """Atomically replace ``target`` with ``staging``."""

    target.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if target.exists():
        backup = target.with_name(f".old-{target.name}-{uuid.uuid4().hex}")
        os.replace(target, backup)
    try:
        os.replace(staging, target)
    except BaseException:
        if backup is not None and backup.exists() and not target.exists():
            os.replace(backup, target)
        raise
    if backup is not None:
        if backup.is_dir():
            shutil.rmtree(backup, ignore_errors=True)
        else:
            backup.unlink(missing_ok=True)


def _default_snapshot_download(
    repo_id: str, *, revision: str, local_dir: str | Path, **kwargs: Any
) -> str:
    """Call ``huggingface_hub.snapshot_download`` for a pinned revision."""

    from huggingface_hub import snapshot_download

    return str(
        snapshot_download(
            repo_id=repo_id,
            revision=revision,
            local_dir=str(local_dir),
            **kwargs,
        )
    )


def download_model(
    settings: Settings,
    name: str,
    *,
    snapshot_download_fn: Callable[..., Any] | None = None,
) -> Path:
    """Download a pinned faster-whisper model snapshot into the data directory.

    Args:
        settings: Settings providing the data directory.
        name: Catalog model name (``tiny``, ``base``, ``small``, ``medium``,
            ``large-v3``).
        snapshot_download_fn: Injectable replacement for
            :func:`huggingface_hub.snapshot_download` (tests mock this).

    Returns:
        Path to the installed model directory
        ``<data>/models/whisper/<name>/<revision>``.

    Side effects:
        Downloads into a staging directory, verifies LFS hashes, writes
        ``.complete.json`` and atomically renames into place.  Already complete
        models are returned without re-downloading.

    Raises:
        ValidationError: Unknown model name.
        DownloadError: Snapshot download or hash verification failed.
    """

    spec = _validate_model(name)
    data_path = Path(settings.data_path)
    name_dir = models_root(settings) / spec.name
    target = name_dir / spec.revision
    with _model_lock(data_path, spec.name):
        if _is_complete(target, spec):
            return target
        name_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(
            tempfile.mkdtemp(prefix=f".staging-{spec.revision[:12]}-", dir=name_dir)
        )
        try:
            downloader = snapshot_download_fn or _default_snapshot_download
            try:
                downloader(spec.repo_id, revision=spec.revision, local_dir=str(staging))
            except DownloadError:
                raise
            except Exception as exc:  # noqa: BLE001 - surface a stable error to the API
                raise DownloadError(f"模型下载失败: {exc}") from exc
            verified = _verify_files(staging, spec)
            size_bytes = _directory_size(staging)
            marker = {
                "name": spec.name,
                "label": spec.label,
                "repo_id": spec.repo_id,
                "revision": spec.revision,
                "installed_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "size_bytes": size_bytes,
                "files": verified,
            }
            _marker_path(staging).write_text(
                json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            try:
                _replace_directory(staging, target)
            except OSError as exc:
                raise DownloadError(f"模型安装失败: {exc}") from exc
            return target
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise


def list_models(settings: Settings) -> list[dict[str, Any]]:
    """Return the local ASR model catalog with install status.

    Each entry has ``name``, ``label``, ``installed``, ``size_bytes``,
    ``download_bytes``, ``revision`` and ``installed_at`` keys.
    """

    entries: list[dict[str, Any]] = []
    root = models_root(settings)
    for spec in catalog.WHISPER_MODELS.values():
        target = root / spec.name / spec.revision
        installed = _is_complete(target, spec)
        marker = _read_marker(target) if installed else None
        size_bytes = 0
        installed_at: str | None = None
        if marker is not None:
            raw_size = marker.get("size_bytes")
            if isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size >= 0:
                size_bytes = raw_size
            raw_at = marker.get("installed_at")
            installed_at = raw_at if isinstance(raw_at, str) else None
        entries.append(
            {
                "name": spec.name,
                "label": spec.label,
                "installed": installed,
                "size_bytes": size_bytes,
                "download_bytes": spec.size_bytes,
                "revision": spec.revision,
                "installed_at": installed_at,
            }
        )
    return entries


def local_model_path(settings: Settings, name: str) -> Path | None:
    """Return the installed directory for a complete local model, or ``None``.

    Intended for ASR integration: callers can pass the returned path to
    faster-whisper instead of letting it download from the network.
    """

    spec = catalog.get_whisper_model(name)
    if spec is None:
        return None
    target = model_install_dir(settings, spec.name, spec.revision)
    if _is_complete(target, spec):
        return target
    return None


def delete_model(settings: Settings, name: str) -> None:
    """Delete all downloaded revisions of a local ASR model.

    Raises:
        ValidationError: Unknown model name.
        NotFoundError: Model is not downloaded.
    """

    spec = _validate_model(name)
    name_dir = models_root(settings) / spec.name
    with _model_lock(Path(settings.data_path), spec.name):
        if not name_dir.exists():
            raise NotFoundError(f"模型 {name} 尚未下载")
        trash = name_dir.with_name(f".deleting-{spec.name}-{uuid.uuid4().hex}")
        os.replace(name_dir, trash)
        shutil.rmtree(trash, ignore_errors=True)

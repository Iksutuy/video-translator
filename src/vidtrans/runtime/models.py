"""Local ASR model management for Whisper and sherpa-onnx models.

Whisper models are stored at ``<data>/models/whisper/<name>/<revision>/`` and
downloaded through ``huggingface_hub.snapshot_download`` into a staging
directory, verified against the pinned LFS SHA-256 digests, marked complete
with ``.complete.json`` and then atomically moved into place.

sherpa-onnx models are stored at ``<data>/models/asr/<name>/<version>/``.
Their pinned ``.tar.bz2`` archives are streamed from whitelisted HTTPS hosts,
verified by size and SHA-256, safely extracted (no absolute paths, traversal,
links or devices), checked for the catalog's required files, marked complete
and atomically installed.

All mutating operations and inference leases use a non-blocking exclusive
cross-process :class:`filelock.FileLock` at
``<data>/models/.locks/<name>.lock`` combined with an in-process ``RLock``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import httpx
from filelock import FileLock, Timeout

from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog, installer

if TYPE_CHECKING:
    from vidtrans.config import Settings

COMPLETE_MARKER = ".complete.json"
MODEL_BUSY_MESSAGE = "模型正在使用或被其他任务占用，请稍后重试"
_CHUNK_SIZE = 1024 * 1024
# Defense-in-depth limits for pinned model archives (the SHA-256 pins the exact
# bytes; these bounds still stop a malformed archive from exhausting the disk).
_MAX_ARCHIVE_MEMBERS = 10_000
_MAX_ARCHIVE_MEMBER_BYTES = 4 * 1024**3
_MAX_ARCHIVE_TOTAL_BYTES = 8 * 1024**3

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


def _validate_model(name: str) -> catalog.AsrModelSpec:
    """Return the catalog spec for an exact local ASR model name or raise."""

    spec = catalog.get_asr_model(name)
    if spec is None:
        raise ValidationError(f"未知的本地语音模型: {name}")
    return spec


def models_root(settings: Settings) -> Path:
    """Return the root directory holding managed Whisper models."""

    return Path(settings.data_path) / "models" / "whisper"


def asr_models_root(settings: Settings) -> Path:
    """Return the root directory holding managed sherpa-onnx ASR models."""

    return Path(settings.data_path) / "models" / "asr"


def model_install_dir(settings: Settings, name: str, revision: str) -> Path:
    """Return the Whisper install path for a specific model revision."""

    return models_root(settings) / name / revision


def asr_model_install_dir(settings: Settings, name: str, version: str) -> Path:
    """Return the sherpa-onnx install path for a specific model version."""

    return asr_models_root(settings) / name / version


def _locks_root(settings: Settings) -> Path:
    """Return the directory holding per-model cross-process lock files."""

    return Path(settings.data_path) / "models" / ".locks"


def model_lock_path(settings: Settings, name: str) -> Path:
    """Return the cross-process lock file path for one catalog model.

    Raises:
        ValidationError: Unknown model name.
    """

    _validate_model(name)
    return _locks_root(settings) / f"{name}.lock"


def _file_lock(settings: Settings, name: str) -> FileLock:
    """Return a fresh ``FileLock`` for ``name``.

    A fresh instance is created for every acquisition so a second acquisition
    in the same process/thread conflicts through the OS lock instead of being
    treated as a re-entrant acquisition of the same ``FileLock`` object.
    """

    locks_root = _locks_root(settings)
    locks_root.mkdir(parents=True, exist_ok=True)
    return FileLock(str(locks_root / f"{name}.lock"))


@contextmanager
def _exclusive_model(settings: Settings, name: str) -> Iterator[None]:
    """Acquire the in-process and cross-process exclusive lock for one model.

    Acquisition is non-blocking for both layers.  The in-process ``RLock`` is
    acquired first and the cross-process file lock second; both are always
    released on normal exit and on exceptions.

    Raises:
        ValidationError: Another thread or process holds the model lease or is
            downloading/deleting the model.
    """

    process_lock = _model_lock(Path(settings.data_path), name)
    if not process_lock.acquire(blocking=False):
        raise ValidationError(MODEL_BUSY_MESSAGE)
    try:
        lock = _file_lock(settings, name)
        try:
            lock.acquire(timeout=0)
        except Timeout as exc:
            raise ValidationError(MODEL_BUSY_MESSAGE) from exc
        try:
            yield
        finally:
            lock.release()
    finally:
        process_lock.release()


@contextmanager
def model_lease(settings: Settings, name: str) -> Iterator[None]:
    """Hold the exclusive model lease while local inference uses a model.

    Download and delete operations use the same lock, so they fail with
    :class:`ValidationError` while the lease is held.  The lease is released
    when the ``with`` block exits, including on exceptions.

    Args:
        settings: Settings providing the data directory.
        name: Catalog model name.

    Yields:
        ``None`` while the lease is held.

    Raises:
        ValidationError: Unknown model name or the model is currently busy.
    """

    spec = _validate_model(name)
    with _exclusive_model(settings, spec.name):
        yield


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


def _write_marker(target: Path, marker: dict[str, Any]) -> None:
    """Write and fsync the completion marker inside ``target``."""

    path = _marker_path(target)
    with path.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(marker, ensure_ascii=False, indent=2))
        handle.flush()
        os.fsync(handle.fileno())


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


def _matches_required(root: Path, pattern: str) -> bool:
    """Return whether ``root`` contains a match for one required file pattern.

    Patterns ending with ``/`` require that directory to contain at least one
    regular file anywhere below it; other patterns are globbed relative to
    ``root`` and require at least one regular file.
    """

    if pattern.endswith("/"):
        directory = root / pattern.rstrip("/")
        if not directory.is_dir():
            return False
        return any(path.is_file() for path in directory.rglob("*"))
    return any(path.is_file() for path in root.glob(pattern))


def _remove_stale_path(path: Path) -> None:
    """Remove one stale staging/backup/deleting file or directory (best effort)."""

    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
        else:
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _cleanup_stale_model_entries(name: str, *, name_dir: Path, root: Path) -> None:
    """Remove crash-left staging/backup/deleting entries for one model.

    Must be called while holding the model's exclusive lock so no other worker
    can own these directories.  Only entries belonging to ``name`` are removed;
    staging directories of other models are untouched, and the caller creates
    its own current staging directory only after this cleanup runs.
    """

    if name_dir.is_dir():
        for pattern in (".staging-*", ".old-*"):
            for entry in name_dir.glob(pattern):
                _remove_stale_path(entry)
    for entry in root.glob(f".deleting-{name}-*"):
        _remove_stale_path(entry)


def _missing_required_files(root: Path, spec: catalog.SherpaModelSpec) -> list[str]:
    """Return the required file patterns that are missing below ``root``."""

    return [
        pattern for pattern in spec.required_files if not _matches_required(root, pattern)
    ]


def _verify_sherpa_files(root: Path, spec: catalog.SherpaModelSpec) -> None:
    """Ensure all required sherpa model files exist below ``root``.

    Raises:
        DownloadError: One or more required files/directories are missing.
    """

    missing = _missing_required_files(root, spec)
    if missing:
        raise DownloadError(f"模型文件缺失: {'、'.join(missing)}")


def _is_complete_sherpa(target: Path, spec: catalog.SherpaModelSpec) -> bool:
    """Return whether ``target`` has a matching marker and required files."""

    marker = _read_marker(target)
    if marker is None:
        return False
    if (
        marker.get("name") != spec.name
        or marker.get("version") != spec.version
        or marker.get("sha256") != spec.sha256
    ):
        return False
    return not _missing_required_files(target, spec)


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


def _fsync_directory(path: Path) -> None:
    """Best-effort fsync of a directory (no-op on platforms without support)."""

    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _validate_tar_member(member: tarfile.TarInfo) -> PurePosixPath | None:
    """Validate one tar member and return its safe relative path.

    Returns ``None`` for the archive root entry.  Rejects links, devices,
    FIFOs, absolute paths, drive prefixes, backslashes and ``..`` traversal.

    Raises:
        DownloadError: The member is unsafe or not a regular file/directory.
    """

    name = member.name
    if member.issym() or member.islnk():
        raise DownloadError(f"模型归档包含不允许的链接成员: {name}")
    if member.isdev() or member.isfifo() or member.ischr() or member.isblk():
        raise DownloadError(f"模型归档包含不允许的设备成员: {name}")
    if not (member.isdir() or member.isreg()):
        raise DownloadError(f"模型归档包含不允许的成员类型: {name}")
    if not name or "\x00" in name or "\\" in name:
        raise DownloadError(f"模型归档包含不安全的路径: {name!r}")
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        raise DownloadError(f"模型归档包含不安全的路径: {name}")
    if path.parts and ":" in path.parts[0]:
        raise DownloadError(f"模型归档包含不安全的路径: {name}")
    if path == PurePosixPath(".") or not path.parts:
        return None
    return path


def _safe_target(destination: Path, relative: PurePosixPath) -> Path:
    """Return the extraction target for ``relative``, ensuring it stays inside.

    Raises:
        DownloadError: The resolved target escapes ``destination``.
    """

    target = destination.joinpath(*relative.parts)
    if not target.resolve().is_relative_to(destination):
        raise DownloadError(f"模型归档包含不安全的路径: {relative}")
    return target


def _safe_extract_tar_bz2(archive: Path, destination: Path) -> None:
    """Safely extract a pinned ``.tar.bz2`` archive into ``destination``.

    All members are validated before any file is written.  Only regular files
    and directories are created; links, devices, FIFOs, absolute paths,
    traversal, duplicate file paths and archives exceeding the member/size
    limits raise :class:`DownloadError`.

    Args:
        archive: Path to the verified ``.tar.bz2`` archive.
        destination: Empty directory receiving the extracted tree.
    """

    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, mode="r:bz2") as tar:
            members = tar.getmembers()
            if len(members) > _MAX_ARCHIVE_MEMBERS:
                raise DownloadError("模型归档成员数量超过限制")
            directories: list[PurePosixPath] = []
            files: list[tuple[tarfile.TarInfo, PurePosixPath]] = []
            seen: set[PurePosixPath] = set()
            total_bytes = 0
            for member in members:
                relative = _validate_tar_member(member)
                if relative is None:
                    continue
                if member.isdir():
                    directories.append(relative)
                    continue
                if relative in seen:
                    raise DownloadError(f"模型归档包含重复路径: {relative}")
                seen.add(relative)
                if member.size < 0 or member.size > _MAX_ARCHIVE_MEMBER_BYTES:
                    raise DownloadError("模型归档成员大小超过限制")
                total_bytes += member.size
                if total_bytes > _MAX_ARCHIVE_TOTAL_BYTES:
                    raise DownloadError("模型归档解压后大小超过限制")
                files.append((member, relative))

            for relative in directories:
                target = _safe_target(destination, relative)
                target.mkdir(parents=True, exist_ok=True)
            for member, relative in files:
                target = _safe_target(destination, relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise DownloadError(f"模型归档成员无法读取: {member.name}")
                written = 0
                with source, target.open("wb") as handle:
                    while True:
                        chunk = source.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > member.size:
                            raise DownloadError(
                                f"模型归档成员大小不符: {member.name}"
                            )
                        handle.write(chunk)
                    if written != member.size:
                        raise DownloadError(f"模型归档成员大小不符: {member.name}")
                    handle.flush()
                    os.fsync(handle.fileno())
    except DownloadError:
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise DownloadError(f"模型归档解压失败: {exc}") from exc


def _locate_model_root(extracted: Path, spec: catalog.SherpaModelSpec) -> Path:
    """Return the directory below ``extracted`` containing the model files.

    Archives normally wrap their contents in a single top-level directory named
    after the release asset; that directory is flattened into the install dir.
    """

    if not _missing_required_files(extracted, spec):
        return extracted
    directories = [child for child in extracted.iterdir() if child.is_dir()]
    for directory in directories:
        if not _missing_required_files(directory, spec):
            return directory
    if len(directories) == 1:
        return directories[0]
    return extracted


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
    client: httpx.Client | None = None,
) -> Path:
    """Download a pinned local ASR model into the data directory.

    Whisper models use the pinned Hugging Face snapshot flow; sherpa-onnx
    models download, verify and safely extract the pinned ``.tar.bz2`` archive.

    Args:
        settings: Settings providing the data directory.
        name: Catalog model name.
        snapshot_download_fn: Injectable replacement for
            :func:`huggingface_hub.snapshot_download` (Whisper tests).
        client: Injectable httpx client for sherpa archive downloads (tests).

    Returns:
        Path to the installed model directory: Whisper
        ``<data>/models/whisper/<name>/<revision>`` or sherpa-onnx
        ``<data>/models/asr/<name>/<version>``.

    Side effects:
        Downloads into a staging directory, verifies size/hashes, writes
        ``.complete.json`` and atomically moves into place.  Already complete
        models are returned without re-downloading.

    Raises:
        ValidationError: Unknown model name or the model is currently in use.
        DownloadError: Download, verification, extraction or install failed.
    """

    spec = _validate_model(name)
    if isinstance(spec, catalog.WhisperModelSpec):
        return _download_whisper(
            settings, spec, snapshot_download_fn=snapshot_download_fn
        )
    return _download_sherpa(settings, spec, client=client)


def _download_whisper(
    settings: Settings,
    spec: catalog.WhisperModelSpec,
    *,
    snapshot_download_fn: Callable[..., Any] | None,
) -> Path:
    """Download and install one pinned faster-whisper snapshot under lease."""

    root = models_root(settings)
    name_dir = root / spec.name
    target = name_dir / spec.revision
    with _exclusive_model(settings, spec.name):
        _cleanup_stale_model_entries(spec.name, name_dir=name_dir, root=root)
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
            _write_marker(staging, marker)
            try:
                _replace_directory(staging, target)
            except OSError as exc:
                raise DownloadError(f"模型安装失败: {exc}") from exc
            _fsync_directory(target)
            _fsync_directory(target.parent)
            return target
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise


def _download_sherpa(
    settings: Settings,
    spec: catalog.SherpaModelSpec,
    *,
    client: httpx.Client | None,
) -> Path:
    """Download, verify, safely extract and install one sherpa-onnx model."""

    root = asr_models_root(settings)
    name_dir = root / spec.name
    target = name_dir / spec.version
    with _exclusive_model(settings, spec.name):
        _cleanup_stale_model_entries(spec.name, name_dir=name_dir, root=root)
        if _is_complete_sherpa(target, spec):
            return target
        name_dir.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=f".staging-{spec.version}-", dir=name_dir))
        try:
            archive = work / spec.archive_name
            installer.download_file(
                spec.url,
                archive,
                expected_sha256=spec.sha256,
                expected_size=spec.size_bytes,
                client=client,
            )
            extracted = work / ".extract"
            extracted.mkdir()
            _safe_extract_tar_bz2(archive, extracted)
            content_root = _locate_model_root(extracted, spec)
            _verify_sherpa_files(content_root, spec)
            size_bytes = _directory_size(content_root)
            marker = {
                "name": spec.name,
                "label": spec.label,
                "kind": spec.kind,
                "version": spec.version,
                "archive": spec.archive_name,
                "sha256": spec.sha256,
                "installed_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "size_bytes": size_bytes,
                "files": list(spec.required_files),
            }
            _write_marker(content_root, marker)
            try:
                _replace_directory(content_root, target)
            except OSError as exc:
                raise DownloadError(f"模型安装失败: {exc}") from exc
            _fsync_directory(target)
            _fsync_directory(target.parent)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            with suppress(OSError):
                name_dir.rmdir()
            raise
        shutil.rmtree(work, ignore_errors=True)
        return target


def list_models(settings: Settings) -> list[dict[str, Any]]:
    """Return the local ASR model catalog with install status.

    Includes Whisper and sherpa-onnx models in catalog order.  Each entry has
    ``name``, ``label``, ``installed``, ``size_bytes``, ``download_bytes``,
    ``revision``, ``installed_at``, ``kind``, ``languages``, ``license`` and
    ``notes`` keys.  For sherpa models ``revision`` is the pinned archive
    version (release date).
    """

    entries: list[dict[str, Any]] = []
    whisper_root = models_root(settings)
    asr_root = asr_models_root(settings)
    for spec in catalog.list_asr_models():
        if isinstance(spec, catalog.WhisperModelSpec):
            target = whisper_root / spec.name / spec.revision
            installed = _is_complete(target, spec)
            revision = spec.revision
        else:
            target = asr_root / spec.name / spec.version
            installed = _is_complete_sherpa(target, spec)
            revision = spec.version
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
                "revision": revision,
                "installed_at": installed_at,
                "kind": spec.kind,
                "languages": list(spec.languages),
                "license": spec.license,
                "notes": spec.notes,
            }
        )
    return entries


def installed_model_path(settings: Settings, name: str) -> Path | None:
    """Return the installed directory for a complete local model, or ``None``.

    Works for both Whisper (``<data>/models/whisper/<name>/<revision>``) and
    sherpa-onnx (``<data>/models/asr/<name>/<version>``) models.  Callers can
    pass the returned path to faster-whisper or sherpa-onnx instead of letting
    them download from the network.
    """

    spec = catalog.get_asr_model(name)
    if spec is None:
        return None
    if isinstance(spec, catalog.WhisperModelSpec):
        target = model_install_dir(settings, spec.name, spec.revision)
        return target if _is_complete(target, spec) else None
    target = asr_model_install_dir(settings, spec.name, spec.version)
    return target if _is_complete_sherpa(target, spec) else None


def local_model_path(settings: Settings, name: str) -> Path | None:
    """Backward-compatible alias for :func:`installed_model_path`."""

    return installed_model_path(settings, name)


def delete_model(settings: Settings, name: str) -> None:
    """Delete all downloaded versions of a local ASR model.

    Acquires the exclusive model lock, so deletion fails while the model is
    leased by inference or another operation holds it.

    Raises:
        ValidationError: Unknown model name or the model is currently in use.
        NotFoundError: Model is not downloaded.
    """

    spec = _validate_model(name)
    if isinstance(spec, catalog.WhisperModelSpec):
        root = models_root(settings)
    else:
        root = asr_models_root(settings)
    name_dir = root / spec.name
    with _exclusive_model(settings, spec.name):
        _cleanup_stale_model_entries(spec.name, name_dir=name_dir, root=root)
        if not name_dir.exists():
            raise NotFoundError(f"模型 {name} 尚未下载")
        trash = name_dir.with_name(f".deleting-{spec.name}-{uuid.uuid4().hex}")
        os.replace(name_dir, trash)
        shutil.rmtree(trash, ignore_errors=True)

"""Managed CJK subtitle font download and registration.

The pinned font (:data:`vidtrans.runtime.catalog.MANAGED_FONT`) is stored at
``<data>/fonts/<name>`` with a ``<data>/fonts/.complete.json`` manifest written
only after the download is verified and atomically moved into place.  A
cross-process file lock plus an in-process lock serializes concurrent repairs so
the font is downloaded at most once per data directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from filelock import FileLock, Timeout

from vidtrans.domain.errors import DownloadError, ValidationError
from vidtrans.runtime import catalog, installer

if TYPE_CHECKING:
    import httpx

    from vidtrans.config import Settings

FONT_LOCK_TIMEOUT_S = 120.0
FONT_LOCK_NAME = ".install.lock"
FONT_MANIFEST_NAME = ".complete.json"

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _process_lock(data_path: Path) -> threading.RLock:
    """Return the process-wide lock guarding font installs for ``data_path``."""

    key = str(Path(data_path).resolve())
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock


def managed_fonts_dir(settings: Settings) -> Path:
    """Return the managed fonts directory ``<data>/fonts``."""

    return Path(settings.data_path) / "fonts"


def installed_font_path(settings: Settings) -> Path:
    """Return the expected installed path of the managed font file."""

    return managed_fonts_dir(settings) / catalog.MANAGED_FONT.name


def font_manifest_path(settings: Settings) -> Path:
    """Return the completion manifest path ``<data>/fonts/.complete.json``."""

    return managed_fonts_dir(settings) / FONT_MANIFEST_NAME


def font_lock_path(settings: Settings) -> Path:
    """Return the cross-process lock path guarding managed font installs."""

    return managed_fonts_dir(settings) / FONT_LOCK_NAME


def _sha256_file(path: Path) -> str:
    """Return the lowercase SHA-256 hex digest of ``path``."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_managed_font(settings: Settings) -> tuple[bool, str]:
    """Validate the registered managed font against the pinned catalog entry.

    Checks that the font file exists with the pinned size, that the completion
    manifest exists and matches the pinned name/digest, and that the on-disk
    bytes still hash to the pinned SHA-256 (so corrupted or tampered files are
    rejected even when the filename matches).

    Args:
        settings: Settings providing the data directory.

    Returns:
        ``(ok, message)``; ``message`` is empty on success and describes the
        first validation failure otherwise.
    """

    font = catalog.MANAGED_FONT
    path = installed_font_path(settings)
    manifest = font_manifest_path(settings)
    if not path.is_file():
        return False, f"managed font file missing: {font.name}"
    try:
        actual_size = path.stat().st_size
    except OSError as exc:
        return False, f"managed font stat failed: {exc}"
    if actual_size != font.size_bytes:
        return False, (
            f"managed font size mismatch: expected {font.size_bytes}, got {actual_size}"
        )
    if not manifest.is_file():
        return False, "managed font manifest missing"
    try:
        marker = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"managed font manifest invalid: {exc}"
    if (
        not isinstance(marker, dict)
        or marker.get("sha256") != font.sha256
        or marker.get("name") != font.name
    ):
        return False, "managed font manifest does not match catalog"
    try:
        actual_sha = _sha256_file(path)
    except OSError as exc:
        return False, f"managed font hash failed: {exc}"
    if actual_sha != font.sha256:
        return False, "managed font SHA-256 mismatch"
    return True, ""


def _font_is_installed(settings: Settings) -> bool:
    """Return whether the pinned font is present, verified and marked complete."""

    return validate_managed_font(settings)[0]


def _write_manifest(settings: Settings, *, size_bytes: int) -> None:
    """Atomically write ``.complete.json`` after the font file is in place.

    Args:
        settings: Settings providing the data directory.
        size_bytes: Verified size of the installed font file.

    Side effects:
        Writes and renames a temporary manifest inside ``<data>/fonts``.
    """

    font = catalog.MANAGED_FONT
    payload = {
        "name": font.name,
        "family": font.family,
        "sha256": font.sha256,
        "size_bytes": size_bytes,
        "license": font.license,
        "source_url": font.url,
        "installed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    fonts_dir = managed_fonts_dir(settings)
    temp_path = fonts_dir / f".manifest-{uuid.uuid4().hex}.tmp"
    try:
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, font_manifest_path(settings))
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def _download_locked(
    settings: Settings, fonts_dir: Path, *, client: httpx.Client | None
) -> Path:
    """Download/verify the font while both install locks are held.

    Returns the installed font path immediately when a verified copy already
    exists, otherwise stages the download and atomically replaces the target
    before writing the completion manifest.
    """

    final_path = installed_font_path(settings)
    if _font_is_installed(settings):
        return final_path
    font = catalog.MANAGED_FONT
    staging = fonts_dir / f".staging-{uuid.uuid4().hex}"
    try:
        installer.download_file(
            font.url,
            staging,
            expected_sha256=font.sha256,
            expected_size=font.size_bytes,
            client=client,
            allowed_hosts=catalog.FONT_DOWNLOAD_HOSTS,
        )
        os.replace(staging, final_path)
    except DownloadError:
        staging.unlink(missing_ok=True)
        raise
    except OSError as exc:
        staging.unlink(missing_ok=True)
        raise DownloadError(f"failed to install managed font: {exc}") from exc
    try:
        _write_manifest(settings, size_bytes=final_path.stat().st_size)
    except OSError as exc:
        raise DownloadError(f"failed to record managed font manifest: {exc}") from exc
    return final_path


def download_managed_font(
    settings: Settings, client: httpx.Client | None = None
) -> Path:
    """Download, verify and register the pinned managed CJK font.

    Args:
        settings: Settings providing the data directory (``<data>/fonts``).
        client: Injectable httpx client for tests; created internally when
            omitted.  Redirect targets and the initial URL are restricted to
            :data:`vidtrans.runtime.catalog.TOOL_DOWNLOAD_HOSTS`.

    Returns:
        Path to the verified installed font file.

    Side effects:
        Creates ``<data>/fonts``, writes the font file and ``.complete.json``
        atomically, and serializes concurrent installs with a file lock.

    Raises:
        DownloadError: On HTTP/size/SHA-256 verification or filesystem failure.
        ValidationError: When another repair holds the font install lock
            longer than :data:`FONT_LOCK_TIMEOUT_S`.
    """

    fonts_dir = managed_fonts_dir(settings)
    try:
        fonts_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DownloadError(f"failed to create fonts directory: {exc}") from exc
    with _process_lock(Path(settings.data_path)):
        try:
            with FileLock(str(font_lock_path(settings)), timeout=FONT_LOCK_TIMEOUT_S):
                return _download_locked(settings, fonts_dir, client=client)
        except Timeout as exc:
            raise ValidationError("字体安装正在被其他操作占用，请稍后重试") from exc

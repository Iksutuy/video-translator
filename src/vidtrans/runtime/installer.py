"""Managed runtime tool installation, activation and rollback.

Tools are installed under ``<data>/runtimes/<tool>/<version>/``.  Downloads
are restricted to HTTPS hosts in :data:`vidtrans.runtime.catalog.TOOL_DOWNLOAD_HOSTS`,
streamed to disk while hashing, verified against the pinned SHA-256 and size,
decompressed (single-file gzip only; no archive extraction), validated by
executing the binaries and then atomically moved into place.  Concurrent
operations for the same data directory are serialized with a re-entrant lock.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import stat
import tempfile
import threading
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlsplit

import httpx
from filelock import FileLock, Timeout

from vidtrans.domain.errors import DownloadError, NotFoundError, ValidationError
from vidtrans.runtime import catalog, resolver
from vidtrans.runtime.state import InstalledVersion, RuntimeState, load_state, save_state

if TYPE_CHECKING:
    from vidtrans.config import Settings
    from vidtrans.runtime.resolver import Runner

_TOOL_IDS = frozenset(catalog.TOOL_IDS)
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_TIMEOUT = httpx.Timeout(connect=15.0, read=300.0, write=30.0, pool=15.0)
_STATE_LOCK_TIMEOUT_S = 120.0
STATE_BUSY_MESSAGE = "运行环境状态正在被其他操作占用，请稍后重试"

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _state_lock(data_path: Path) -> threading.RLock:
    """Return the process-wide lock guarding state mutations for ``data_path``."""

    key = str(Path(data_path).resolve())
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock


def state_lock_path(settings: Settings) -> Path:
    """Return the cross-process lock file guarding runtime state mutations."""

    return runtimes_root(settings) / ".state.lock"


@contextmanager
def _state_guard(settings: Settings) -> Iterator[None]:
    """Serialize runtime state mutations across threads and processes.

    The in-process ``RLock`` is acquired first and the cross-process
    :class:`filelock.FileLock` at ``<data>/runtimes/.state.lock`` second (the
    fixed order prevents deadlocks between the two layers); both are released
    on exit and on exceptions.  Waiting for the cross-process lock is bounded
    by :data:`_STATE_LOCK_TIMEOUT_S`: on timeout a clear
    :class:`ValidationError` (:data:`STATE_BUSY_MESSAGE`) is raised instead of
    blocking indefinitely.

    The lock covers the whole operation, including tool download/validation,
    so concurrent workers cannot install or mutate the same runtime state; the
    tradeoff is that a long download can make a second worker wait up to the
    timeout before receiving the busy error.
    """

    data_path = Path(settings.data_path)
    with _state_lock(data_path):
        lock_path = state_lock_path(settings)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(lock_path))
        try:
            lock.acquire(timeout=_STATE_LOCK_TIMEOUT_S)
        except Timeout as exc:
            raise ValidationError(STATE_BUSY_MESSAGE) from exc
        try:
            yield
        finally:
            lock.release()


def validate_tool(tool: str) -> str:
    """Validate a tool id against the catalog whitelist."""

    if tool not in _TOOL_IDS:
        raise ValidationError(f"未知的运行环境工具: {tool}")
    return tool


def _validate_version_syntax(version: str) -> str:
    """Reject unsafe version strings (path traversal, separators, etc.)."""

    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise ValidationError(f"无效的版本号: {version!r}")
    return version


def _lookup_release(tool: str, version: str | None) -> catalog.ToolRelease:
    """Resolve an installable catalog release for ``tool``/``version``."""

    validate_tool(tool)
    if version is None or version == "":
        release = catalog.latest_release(tool)
        if release is None:
            raise ValidationError(f"工具 {tool} 没有可安装的版本")
        return release
    _validate_version_syntax(version)
    release = catalog.get_release(tool, version)
    if release is None:
        raise ValidationError(f"工具 {tool} 不支持版本 {version}")
    return release


def runtimes_root(settings: Settings) -> Path:
    """Return the managed runtimes directory for a data directory."""

    return Path(settings.data_path) / "runtimes"


def tool_install_dir(settings: Settings, tool: str, version: str) -> Path:
    """Return ``<data>/runtimes/<tool>/<version>`` after validating names."""

    validate_tool(tool)
    _validate_version_syntax(version)
    return runtimes_root(settings) / tool / version


def validate_download_url(
    url: str,
    *,
    allowed_hosts: Mapping[str, object] | frozenset[str] = catalog.TOOL_DOWNLOAD_HOSTS,
) -> str:
    """Validate that ``url`` is HTTPS on a whitelisted host.

    Returns ``url`` for convenient chaining; raises :class:`DownloadError`.
    """

    parsed = urlsplit(url)
    if parsed.scheme != "https":
        raise DownloadError(f"download URL must use HTTPS: {url}")
    host = (parsed.hostname or "").lower()
    if not host or host not in allowed_hosts:
        raise DownloadError(f"download host not allowed: {host or url}")
    return url


def _download_into(
    client: httpx.Client,
    url: str,
    destination: Path,
    *,
    allowed_hosts: frozenset[str],
    max_redirects: int,
) -> tuple[str, int]:
    """Stream a URL to ``destination`` following whitelisted redirects.

    Returns ``(sha256_hex, size_bytes)`` of the downloaded bytes.
    """

    current = url
    for _ in range(max_redirects + 1):
        validate_download_url(current, allowed_hosts=allowed_hosts)
        try:
            with client.stream("GET", current, follow_redirects=False) as response:
                if response.status_code in _REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise DownloadError("download redirect without Location header")
                    current = urljoin(current, location)
                    continue
                if response.status_code != 200:
                    raise DownloadError(f"download failed with HTTP {response.status_code}")
                digest = hashlib.sha256()
                size = 0
                with destination.open("wb") as handle:
                    for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        digest.update(chunk)
                        size += len(chunk)
                        handle.write(chunk)
                return digest.hexdigest(), size
        except httpx.HTTPError as exc:
            raise DownloadError(f"download failed: {exc}") from exc
    raise DownloadError("too many redirects")


def download_file(
    url: str,
    destination: Path,
    *,
    expected_sha256: str,
    expected_size: int | None = None,
    client: httpx.Client | None = None,
    allowed_hosts: frozenset[str] = catalog.TOOL_DOWNLOAD_HOSTS,
    max_redirects: int = 5,
) -> None:
    """Download and verify one file to ``destination``.

    Args:
        url: HTTPS URL on a whitelisted host.
        destination: Target file path.
        expected_sha256: Expected lowercase SHA-256 hex digest.
        expected_size: Optional expected exact byte size.
        client: Injectable httpx client (must not follow redirects).
        allowed_hosts: Host whitelist applied to every redirect hop.
        max_redirects: Maximum redirect hops.

    Side effects:
        Writes ``destination``; removes it again on any verification failure.

    Raises:
        DownloadError: On disallowed hosts, HTTP failures, hash/size mismatch.
    """

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    owns_client = client is None
    http_client = client or httpx.Client(follow_redirects=False, timeout=_DEFAULT_TIMEOUT)
    try:
        actual_sha, actual_size = _download_into(
            http_client,
            url,
            destination,
            allowed_hosts=allowed_hosts,
            max_redirects=max_redirects,
        )
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    finally:
        if owns_client:
            http_client.close()
    try:
        if expected_size is not None and actual_size != expected_size:
            raise DownloadError(
                f"download size mismatch: expected {expected_size}, got {actual_size}"
            )
        if actual_sha.lower() != expected_sha256.lower():
            raise DownloadError(
                f"SHA-256 mismatch: expected {expected_sha256}, got {actual_sha}"
            )
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def extract_gzip(source: Path, destination: Path) -> None:
    """Decompress a single-file ``.gz`` asset into ``destination``."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with gzip.open(source, "rb") as compressed, destination.open("wb") as output:
            shutil.copyfileobj(compressed, output, length=1024 * 1024)
    except (OSError, EOFError) as exc:
        destination.unlink(missing_ok=True)
        raise DownloadError(f"failed to decompress {source.name}: {exc}") from exc


def _chmod_executable(path: Path) -> None:
    """Make a POSIX binary executable (no-op on Windows)."""

    if os.name == "nt":
        return
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _directory_size(path: Path) -> int:
    """Return the total size of all regular files below ``path``."""

    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _expected_binaries(assets: Sequence[catalog.DownloadAsset], platform: str) -> set[str]:
    """Return installed binary filenames expected for a release."""

    return {catalog.binary_name(asset.component, platform) for asset in assets}


def _is_installed(final_dir: Path, expected: set[str]) -> bool:
    """Return whether ``final_dir`` already contains all expected binaries."""

    return final_dir.is_dir() and all((final_dir / name).is_file() for name in expected)


def _replace_directory(staging: Path, final_dir: Path) -> None:
    """Atomically move ``staging`` to ``final_dir``, replacing any old dir."""

    final_dir.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if final_dir.exists():
        backup = final_dir.with_name(f".old-{final_dir.name}-{uuid.uuid4().hex}")
        os.replace(final_dir, backup)
    try:
        os.replace(staging, final_dir)
    except BaseException:
        if backup is not None and backup.exists() and not final_dir.exists():
            os.replace(backup, final_dir)
        raise
    if backup is not None:
        if backup.is_dir():
            shutil.rmtree(backup, ignore_errors=True)
        else:
            backup.unlink(missing_ok=True)


def _record_installed(
    state: RuntimeState, tool: str, version: str, install_dir: Path
) -> None:
    """Record an installed version in state (preserving existing timestamp)."""

    tool_state = state.for_tool(tool)
    if version not in tool_state.installed:
        tool_state.installed[version] = InstalledVersion(
            version=version,
            installed_at=datetime.now(UTC).isoformat(timespec="seconds"),
            size_bytes=_directory_size(install_dir),
        )


def _platform_assets(
    tool: str, release: catalog.ToolRelease
) -> tuple[str, tuple[catalog.DownloadAsset, ...]]:
    """Return the current platform key and assets for a release."""

    platform = catalog.platform_key()
    assets = release.assets.get(platform)
    if not assets:
        raise ValidationError(
            f"工具 {tool} 版本 {release.version} 不支持当前平台 {platform}"
        )
    return platform, tuple(assets)


def _stage_and_validate(
    settings: Settings,
    tool: str,
    release: catalog.ToolRelease,
    platform: str,
    assets: Sequence[catalog.DownloadAsset],
    *,
    client: httpx.Client | None,
    runner: Runner | None,
) -> Path:
    """Download assets into a staging dir, validate them and return the dir."""

    tool_root = runtimes_root(settings) / tool
    tool_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".staging-{release.version}-", dir=tool_root))
    try:
        for asset in assets:
            downloaded = staging / asset.filename
            download_file(
                asset.url,
                downloaded,
                expected_sha256=asset.sha256,
                expected_size=asset.size_bytes,
                client=client,
            )
            binary = staging / catalog.binary_name(asset.component, platform)
            if asset.filename.endswith(".gz"):
                extract_gzip(downloaded, binary)
                downloaded.unlink(missing_ok=True)
            else:
                os.replace(downloaded, binary)
            _chmod_executable(binary)
        if tool == "yt-dlp":
            binary = staging / catalog.binary_name("yt-dlp", platform)
            ok, message = resolver.validate_installation(
                "yt-dlp", (str(binary),), runner=runner
            )
            if not ok:
                raise DownloadError(f"yt-dlp 校验失败: {message}")
        elif tool == "ffmpeg":
            ffmpeg_bin = staging / catalog.binary_name("ffmpeg", platform)
            ffprobe_bin = staging / catalog.binary_name("ffprobe", platform)
            ok, message = resolver.validate_installation(
                "ffmpeg", (str(ffmpeg_bin),), runner=runner
            )
            if not ok:
                raise DownloadError(f"ffmpeg 校验失败: {message}")
            ok, message = resolver.validate_installation(
                "ffprobe", (str(ffprobe_bin),), runner=runner
            )
            if not ok:
                raise DownloadError(f"ffprobe 校验失败: {message}")
        return staging
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def install_tool(
    settings: Settings,
    tool: str,
    version: str | None = None,
    *,
    client: httpx.Client | None = None,
    runner: Runner | None = None,
) -> str:
    """Download, verify, validate and atomically install a managed tool version.

    Args:
        settings: Settings providing the data directory.
        tool: Tool id (``yt-dlp`` or ``ffmpeg``).
        version: Catalog version; empty/``None`` selects the latest release.
        client: Injectable httpx client used for asset downloads.
        runner: Injectable subprocess runner for execution validation.

    Returns:
        The installed version string.  Installation does not change the active
        version (``activate_tool`` does).

    Side effects:
        Writes ``<data>/runtimes/<tool>/<version>/`` and updates ``state.json``.

    Raises:
        ValidationError: Unknown tool/version/platform or unsafe identifiers.
        DownloadError: Download, hash/size verification or validation failure.
    """

    validate_tool(tool)
    release = _lookup_release(tool, version)
    platform, assets = _platform_assets(tool, release)
    expected = _expected_binaries(assets, platform)
    final_dir = tool_install_dir(settings, tool, release.version)

    with _state_guard(settings):
        if _is_installed(final_dir, expected):
            state = load_state(Path(settings.data_path))
            before = state.tools.get(tool)
            had_entry = bool(before and release.version in before.installed)
            _record_installed(state, tool, release.version, final_dir)
            if not had_entry:
                save_state(Path(settings.data_path), state)
            return release.version

        staging = _stage_and_validate(
            settings, tool, release, platform, assets, client=client, runner=runner
        )
        try:
            _replace_directory(staging, final_dir)
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise DownloadError(f"failed to install {tool} {release.version}: {exc}") from exc

        state = load_state(Path(settings.data_path))
        _record_installed(state, tool, release.version, final_dir)
        save_state(Path(settings.data_path), state)
        return release.version


def activate_tool(settings: Settings, tool: str, version: str) -> str:
    """Activate an installed tool version, recording the previous one.

    Args:
        settings: Settings providing the data directory.
        tool: Tool id.
        version: Installed version to activate.

    Returns:
        The activated version string.

    Raises:
        ValidationError: Unsafe version string or missing version argument.
        NotFoundError: Version is not installed.
    """

    validate_tool(tool)
    _validate_version_syntax(version)
    data_path = Path(settings.data_path)
    with _state_guard(settings):
        state = load_state(data_path)
        tool_state = state.for_tool(tool)
        install_dir = tool_install_dir(settings, tool, version)
        if version not in tool_state.installed or not install_dir.is_dir():
            raise NotFoundError(f"版本 {version} 尚未安装")
        if tool_state.active != version:
            if tool_state.active is not None:
                tool_state.previous = tool_state.active
            tool_state.active = version
            save_state(data_path, state)
        return version


def rollback_tool(settings: Settings, tool: str) -> str:
    """Roll back to the previous version (``previous`` is consumed).

    Returns:
        The version that is now active.

    Raises:
        ValidationError: No previous version is recorded or it is missing.
    """

    validate_tool(tool)
    data_path = Path(settings.data_path)
    with _state_guard(settings):
        state = load_state(data_path)
        tool_state = state.for_tool(tool)
        previous = tool_state.previous
        if not previous or previous not in tool_state.installed:
            raise ValidationError("没有可回滚的历史版本")
        install_dir = tool_install_dir(settings, tool, previous)
        if not install_dir.is_dir():
            raise ValidationError(f"历史版本 {previous} 的文件已丢失")
        tool_state.active = previous
        tool_state.previous = None
        save_state(data_path, state)
        return previous


def delete_tool_version(settings: Settings, tool: str, version: str) -> None:
    """Delete one installed version (active versions cannot be deleted).

    Raises:
        ValidationError: Unsafe version string or version is currently active.
        NotFoundError: Version is not installed.
    """

    validate_tool(tool)
    _validate_version_syntax(version)
    data_path = Path(settings.data_path)
    with _state_guard(settings):
        state = load_state(data_path)
        tool_state = state.for_tool(tool)
        if version not in tool_state.installed:
            raise NotFoundError(f"版本 {version} 尚未安装")
        if tool_state.active == version:
            raise ValidationError("无法删除当前激活的版本，请先激活其他版本或回滚")
        install_dir = tool_install_dir(settings, tool, version)
        trash: Path | None = None
        if install_dir.exists():
            trash = install_dir.with_name(f".deleting-{version}-{uuid.uuid4().hex}")
            os.replace(install_dir, trash)
        del tool_state.installed[version]
        if tool_state.previous == version:
            tool_state.previous = None
        try:
            save_state(data_path, state)
        except BaseException:
            if trash is not None and trash.exists() and not install_dir.exists():
                os.replace(trash, install_dir)
            raise
        if trash is not None:
            shutil.rmtree(trash, ignore_errors=True)


def installed_versions(settings: Settings, tool: str) -> list[InstalledVersion]:
    """Return installed version metadata for a tool."""

    validate_tool(tool)
    state = load_state(Path(settings.data_path))
    tool_state = state.tools.get(tool)
    if tool_state is None:
        return []
    return sorted(tool_state.installed.values(), key=lambda item: item.version)


def tool_state(settings: Settings, tool: str) -> tuple[str | None, str | None]:
    """Return ``(active_version, previous_version)`` for a tool."""

    validate_tool(tool)
    state = load_state(Path(settings.data_path))
    tool_state = state.tools.get(tool)
    if tool_state is None:
        return None, None
    return tool_state.active, tool_state.previous

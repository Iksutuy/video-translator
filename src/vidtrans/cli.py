"""Command line entry point: serve, worker, check and password hashing."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vidtrans import __version__
from vidtrans.config import Settings, load_settings
from vidtrans.runtime import catalog
from vidtrans.runtime.resolver import (
    ProbeSnapshot,
    ResolvedTool,
    ToolProbe,
    probe_encoders,
    probe_filters,
    probe_version,
    probe_ytdlp_version,
    resolve_ffmpeg,
    resolve_ffprobe,
    resolve_ytdlp,
)

MIN_FREE_DISK_BYTES = 2 * 1024**3
MIN_AVAILABLE_MEMORY_BYTES = 1 * 1024**3
_CHECK_TIMEOUT_S = 15
_FONT_SUFFIXES = frozenset({".ttf", ".ttc", ".otf", ".otc"})
_PLATFORM_FONT_FALLBACKS: dict[str, tuple[str, ...]] = {
    "win32": (
        "Microsoft YaHei",
        "SimHei",
        "SimSun",
        "Microsoft JhengHei",
        "DengXian",
        "Noto Sans CJK SC",
    ),
    "darwin": (
        "PingFang SC",
        "Hiragino Sans GB",
        "STHeiti",
        "Heiti SC",
        "Songti SC",
        "Noto Sans CJK SC",
    ),
    "linux": (
        "Noto Sans CJK SC",
        "Noto Sans SC",
        "Source Han Sans SC",
        "WenQuanYi Zen Hei",
        "WenQuanYi Micro Hei",
        "Droid Sans Fallback",
    ),
}
# Loose filename/registry markers for well-known CJK families. Matching is
# substring-based after stripping punctuation, so TTC collections such as
# "NotoSansCJK-Regular.ttc" are found without parsing font internals.
_FONT_FILE_ALIASES: dict[str, tuple[str, ...]] = {
    "notosanscjksc": ("notosanscjk", "notosanssc"),
    "notosanssc": ("notosanssc",),
    "microsoftyahei": ("microsoftyahei", "msyh"),
    "simhei": ("simhei",),
    "simsun": ("simsun",),
    "microsoftjhenghei": ("microsoftjhenghei", "msjh"),
    "dengxian": ("dengxian", "deng"),
    "pingfangsc": ("pingfang",),
    "hiraginosansgb": ("hiraginosansgb",),
    "stheiti": ("stheiti",),
    "heitisc": ("heitisc", "stheiti"),
    "songtisc": ("songtisc", "songti"),
    "sourcehansanssc": ("sourcehansanssc",),
    "wenquanyizenhei": ("wenquanyizenhei", "wqyzenhei"),
    "wenquanyimicrohei": ("wenquanyimicrohei", "wqymicrohei"),
    "droidsansfallback": ("droidsansfallback",),
}

Runner = Callable[..., Any]
DiskUsage = tuple[int, int, int]
MemoryStatus = tuple[int, int]


@dataclass(frozen=True, slots=True)
class FontMatch:
    """A CJK-capable font family found on the machine."""

    family: str
    path: str


def _platform_key(platform: str) -> str:
    """Normalize ``sys.platform`` values to the keys used by font tables."""

    if platform.startswith("win"):
        return "win32"
    if platform == "darwin":
        return "darwin"
    return "linux"


def _normalize_font_name(name: str) -> str:
    """Lowercase a font family/file name and drop punctuation for loose matching."""

    return re.sub(r"[^a-z0-9]+", "", name.casefold())


def _font_markers(family: str) -> tuple[str, ...]:
    """Return filename/registry markers that identify a font family."""

    normalized = _normalize_font_name(family)
    if not normalized:
        return ()
    return (normalized, *_FONT_FILE_ALIASES.get(normalized, ()))


def _platform_font_dirs(platform: str) -> list[Path]:
    """Return the default font directories for the given platform."""

    home = Path.home()
    if platform.startswith("win"):
        windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        dirs = [windows_dir / "Fonts"]
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            dirs.append(Path(local_app_data) / "Microsoft" / "Windows" / "Fonts")
        return dirs
    if platform == "darwin":
        return [
            Path("/System/Library/Fonts"),
            Path("/System/Library/Fonts/Supplemental"),
            Path("/Library/Fonts"),
            home / "Library" / "Fonts",
        ]
    return [
        home / ".local" / "share" / "fonts",
        home / ".fonts",
        Path("/usr/local/share/fonts"),
        Path("/usr/share/fonts"),
    ]


def _windows_font_registry_entries() -> list[tuple[str, str]]:
    """Read friendly-name -> file mappings from the Windows font registry."""

    if not sys.platform.startswith("win"):
        return []
    try:
        import winreg
    except ImportError:
        return []
    key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
    entries: list[tuple[str, str]] = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    if isinstance(value, str):
                        entries.append((name, value))
                    index += 1
        except OSError:
            continue
    return entries


def _font_faces(
    platform: str,
    font_dirs: Sequence[Path],
    registry_entries: Sequence[tuple[str, str]] | None,
) -> list[tuple[str, str]]:
    """Collect (label, location) pairs from font directories and the registry."""

    faces: list[tuple[str, str]] = []
    for directory in font_dirs:
        try:
            if not directory.is_dir():
                continue
            paths = sorted(directory.rglob("*"))
        except OSError:
            continue
        for entry in paths:
            try:
                is_file = entry.is_file()
            except OSError:
                continue
            if is_file and entry.suffix.lower() in _FONT_SUFFIXES:
                faces.append((entry.stem, str(entry)))
    entries = registry_entries
    if entries is None and _platform_key(platform) == "win32":
        entries = _windows_font_registry_entries()
    for name, value in entries or ():
        faces.append((name, value))
    return faces


def find_installed_font(
    family: str,
    *,
    platform: str | None = None,
    font_dirs: Sequence[Path] | None = None,
    registry_entries: Sequence[tuple[str, str]] | None = None,
) -> FontMatch | None:
    """Find a CJK font family by scanning font directories (never ``fc-list``).

    Linux scans the XDG/system font directories, macOS scans the system/user
    font directories and Windows scans the font directory plus the font
    registry. When ``family`` is missing, well-known CJK fallbacks for the
    platform are tried in order. Registry entries are injected in tests.
    """

    resolved_platform = platform or sys.platform
    dirs = list(font_dirs) if font_dirs is not None else _platform_font_dirs(resolved_platform)
    faces = _font_faces(resolved_platform, dirs, registry_entries)
    candidates: list[str] = []
    fallbacks = _PLATFORM_FONT_FALLBACKS[_platform_key(resolved_platform)]
    for name in (family, *fallbacks):
        if name and name not in candidates:
            candidates.append(name)
    for name in candidates:
        markers = _font_markers(name)
        if not markers:
            continue
        for label, location in faces:
            normalized = _normalize_font_name(label)
            if any(marker in normalized for marker in markers):
                return FontMatch(family=name, path=location)
    return None


def _disk_usage_probe(path: Path) -> DiskUsage:
    """Return ``(total, used, free)`` bytes for the filesystem holding ``path``."""

    usage = shutil.disk_usage(path)
    return int(usage.total), int(usage.used), int(usage.free)


def _memory_probe() -> MemoryStatus:
    """Return ``(total, available)`` physical memory in bytes."""

    import psutil

    info = psutil.virtual_memory()
    return int(info.total), int(info.available)


def _cuda_probe() -> bool:
    """Return whether CTranslate2 reports a usable CUDA device."""

    from vidtrans.infra.device import detect_cuda

    try:
        return bool(detect_cuda())
    except Exception:  # noqa: BLE001 - GPU detection must never crash the check
        return False


def _ytdlp_probe(
    settings: Settings | None = None,
    *,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[bool, str]:
    """Resolve yt-dlp and probe its version (metadata fast path for dev builds).

    Returns:
        ``(ok, version_or_error)``.  The in-process dev/frozen module reports
        its version from package metadata without spawning a subprocess; managed
        and bundled binaries still execute ``--version``, falling back to the
        subprocess probe when metadata is unavailable.
    """

    resolved = resolve_ytdlp(settings, env=env)
    if not resolved.command:
        return False, resolved.message or "yt-dlp not found"
    ok, version, message = probe_ytdlp_version(resolved, runner=runner)
    if ok and version:
        return True, version
    return False, message or "yt-dlp failed"


def _check(
    name: str,
    ok: bool,
    value: Any,
    *,
    label: str | None = None,
    required: bool = True,
    detail: str = "",
    path: str | None = None,
    source: str | None = None,
    applicable: bool = True,
) -> dict[str, Any]:
    """Build one environment check entry (name/label/ok/required/...).

    ``applicable`` marks platform/hardware capability checks that do not apply
    to the current host (for example VideoToolbox off macOS); such checks keep
    their raw capability ``ok`` value but are excluded from failure aggregation.
    ``repair`` is filled in by :func:`_attach_repair_metadata` after collection.
    """

    return {
        "name": name,
        "label": label or name,
        "ok": bool(ok),
        "required": required,
        "applicable": bool(applicable),
        "value": value,
        "detail": detail,
        "path": path,
        "source": source or ("path" if ok else "missing"),
        "repair": None,
    }


def _host_source(ok: bool) -> str:
    """Return the check source enum for a non-binary host/filesystem check."""

    return "path" if ok else "missing"


def _probe_binary_version(
    run: Runner, tool: str, command: tuple[str, ...]
) -> tuple[bool, str, str]:
    """Probe an executable's version and return ``(ok, value, detail)``."""

    if not command:
        message = f"{tool} not found"
        return False, message, message
    ok, version, message = probe_version(tool, command, runner=run)
    if ok and version:
        return True, version, ""
    failure = message or f"{tool} failed"
    return False, failure, failure


def _effective_font_dirs(
    settings: Settings,
    platform: str | None,
    font_dirs: Sequence[Path] | None,
) -> list[Path]:
    """Return font search directories with ``<data>/fonts`` always appended."""

    from vidtrans.runtime.fonts import managed_fonts_dir

    resolved_platform = platform or sys.platform
    managed_dir = managed_fonts_dir(settings)
    if font_dirs is None:
        return [*_platform_font_dirs(resolved_platform), managed_dir]
    return [*font_dirs, managed_dir]


def _resolve_font_match(
    settings: Settings,
    *,
    platform: str | None = None,
    font_dirs: Sequence[Path] | None = None,
    registry_entries: Sequence[tuple[str, str]] | None = None,
) -> tuple[FontMatch | None, str]:
    """Resolve the installed CJK font and validate a matched managed font.

    Returns ``(match, managed_problem)``.  When the selected match is the
    pinned managed font file, its size/SHA-256/manifest are verified; a
    corrupted managed font is treated as missing (``match=None``) with a
    diagnostic in ``managed_problem`` so the check fails and offers a
    ``download_font`` repair.
    """

    from vidtrans.runtime.fonts import (
        installed_font_path,
        managed_fonts_dir,
        validate_managed_font,
    )

    search_dirs = _effective_font_dirs(settings, platform, font_dirs)
    match = find_installed_font(
        settings.font_name,
        platform=platform,
        font_dirs=search_dirs,
        registry_entries=registry_entries,
    )
    if match is None:
        return None, ""
    try:
        is_managed = (
            Path(match.path).resolve() == installed_font_path(settings).resolve()
        )
    except OSError:
        is_managed = False
    if is_managed:
        ok, message = validate_managed_font(settings)
        if not ok:
            # A corrupt/unregistered managed font must not block a valid
            # platform fallback; retry without the managed directory.
            managed_dir = managed_fonts_dir(settings)
            try:
                managed_resolved = managed_dir.resolve()
                fallback_dirs = [
                    directory
                    for directory in search_dirs
                    if directory.resolve() != managed_resolved
                ]
            except OSError:
                fallback_dirs = [
                    directory for directory in search_dirs if directory != managed_dir
                ]
            fallback_match = find_installed_font(
                settings.font_name,
                platform=platform,
                font_dirs=fallback_dirs,
                registry_entries=registry_entries,
            )
            if fallback_match is not None:
                return fallback_match, message
            return None, message
    return match, ""


def resolve_subtitle_font(
    settings: Settings,
    *,
    platform: str | None = None,
    font_dirs: Sequence[Path] | None = None,
    registry_entries: Sequence[tuple[str, str]] | None = None,
) -> FontMatch | None:
    """Return the installed CJK font (fallback-aware) used for rendering.

    Searches the same directories as the environment font check (platform font
    directories plus ``<data>/fonts``) and validates a matched managed font, so
    the family passed to ASS matches the family that actually satisfied the
    check (including a platform fallback when the requested family is absent).
    """

    return _resolve_font_match(
        settings,
        platform=platform,
        font_dirs=font_dirs,
        registry_entries=registry_entries,
    )[0]


def _ytdlp_probe_result(
    ytdlp_probe: Callable[[], tuple[bool, str]] | None,
    resolved: ResolvedTool,
    run: Runner,
) -> tuple[bool, Any, str]:
    """Probe yt-dlp once and return ``(ok, value, detail)`` for the check row.

    An injected ``ytdlp_probe`` overrides the resolver (tests).  Otherwise the
    resolved candidate is probed via :func:`probe_ytdlp_version`, which reads
    package metadata for the in-process dev/frozen module and executes
    ``--version`` for binaries (or as a fallback when metadata is missing).
    """

    if ytdlp_probe is not None:
        ytdlp_ok, ytdlp_value = ytdlp_probe()
        ytdlp_detail = "" if ytdlp_ok else str(ytdlp_value)
        return bool(ytdlp_ok), ytdlp_value, ytdlp_detail
    if not resolved.command:
        value = resolved.message or "yt-dlp not found"
        return False, value, str(value)
    ok, version, message = probe_ytdlp_version(resolved, runner=run)
    if ok and version:
        return True, version, ""
    value = message or "yt-dlp failed"
    return False, value, str(value)


def _cuda_probe_result(cuda_check: Callable[[], bool]) -> tuple[bool, Any, str, bool]:
    """Run the CUDA probe; return ``(available, value, detail, probe_failed)``.

    A ``False`` result means no usable CUDA device was found (unavailable),
    while an exception means the probe itself failed; callers distinguish the
    two for applicability/repair hints.  Detection errors never escape.
    """

    try:
        available = bool(cuda_check())
        return available, available, "", False
    except Exception as exc:  # noqa: BLE001 - detection must never crash the check
        return False, str(exc), str(exc), True


def _tool_probe(
    tool: str,
    ok: bool,
    value: Any,
    detail: str,
    resolved: ResolvedTool,
) -> ToolProbe:
    """Build one snapshot entry from a check probe result and resolution."""

    if ok:
        return ToolProbe(
            tool=tool,
            ok=True,
            version=str(value) if value is not None else "",
            message="",
            path=resolved.path,
            source=resolved.source,
        )
    return ToolProbe(
        tool=tool,
        ok=False,
        version="",
        message=detail or str(value or ""),
        path=resolved.path,
        source=resolved.source,
    )


def _repair_entry(
    kind: str,
    label: str,
    *,
    target: str | None = None,
    hint: str | None = None,
) -> dict[str, Any]:
    """Build one check ``repair`` DTO (kind/label/target/hint)."""

    return {"kind": kind, "label": label, "target": target, "hint": hint}


def _ffmpeg_override_repair() -> dict[str, Any]:
    """Return the manual repair hint when ffmpeg resolution is overridden."""

    return _repair_entry(
        "manual",
        "手动修复",
        hint=(
            "检测到 ffmpeg 路径通过环境变量或配置覆盖，自动修复不会生效；"
            "请移除覆盖或手动修复后重试。"
        ),
    )


def _ffprobe_override_repair() -> dict[str, Any]:
    """Return the manual repair hint when ffprobe resolution is overridden."""

    return _repair_entry(
        "manual",
        "手动修复",
        hint=(
            "检测到 ffprobe 路径通过环境变量或配置覆盖，自动修复不会生效；"
            "请移除覆盖或手动修复后重试。"
        ),
    )


def _ytdlp_override_repair() -> dict[str, Any]:
    """Return the manual repair hint when yt-dlp resolution is overridden."""

    return _repair_entry(
        "manual",
        "手动修复",
        hint=(
            "检测到 yt-dlp 路径通过环境变量或配置覆盖，自动修复不会生效；"
            "请移除覆盖或手动修复后重试。"
        ),
    )


def _attach_repair_metadata(
    checks: list[dict[str, Any]],
    *,
    platform_key: str,
    ffmpeg_source: str,
    ffprobe_source: str,
    ytdlp_source: str,
) -> None:
    """Attach actionable ``repair`` metadata to failed applicable checks.

    Only failed, applicable checks receive a repair action; passing or
    non-applicable checks always carry ``repair=None``.  Hardware-only checks
    get manual guidance instead of a fake automatic repair.  ffmpeg and ffprobe
    overrides are tracked separately: a ``VIDTRANS_FFMPEG`` override does not
    block repairing ffprobe (managed ffmpeg provides ffprobe) and a broken
    ``VIDTRANS_FFPROBE`` override only makes the ffprobe check manual.
    """

    for check in checks:
        name = str(check.get("name", ""))
        if not check.get("applicable", True) or check.get("ok"):
            check["repair"] = None
            continue
        repair: dict[str, Any] | None
        if name in {"ffmpeg", "libass", "libx264"}:
            repair = (
                _ffmpeg_override_repair()
                if ffmpeg_source == "env"
                else _repair_entry("install_tool", "安装受管 ffmpeg", target="ffmpeg")
            )
        elif name == "ffprobe":
            repair = (
                _ffprobe_override_repair()
                if ffprobe_source == "env"
                else _repair_entry("install_tool", "安装受管 ffmpeg", target="ffmpeg")
            )
        elif name == "yt_dlp":
            repair = (
                _ytdlp_override_repair()
                if ytdlp_source == "env"
                else _repair_entry("install_tool", "安装受管 yt-dlp", target="yt-dlp")
            )
        elif name == "font":
            repair = _repair_entry(
                "download_font",
                f"下载并安装 {catalog.MANAGED_FONT.family} 字体",
                target=catalog.MANAGED_FONT.family,
            )
        elif name == "data_dir_writable":
            repair = _repair_entry("ensure_dir", "创建数据目录")
        elif name == "disk":
            repair = _repair_entry(
                "manual",
                "释放磁盘空间",
                hint="可用磁盘空间不足，请手动清理磁盘后重试。",
            )
        elif name == "memory":
            repair = _repair_entry(
                "manual",
                "释放可用内存",
                hint="可用内存不足，请关闭占用内存的程序后重试。",
            )
        elif name == "videotoolbox":
            if platform_key != "darwin":
                repair = None
            elif ffmpeg_source == "env":
                repair = _ffmpeg_override_repair()
            elif ffmpeg_source == "managed":
                repair = _repair_entry(
                    "manual",
                    "手动处理 VideoToolbox",
                    hint=(
                        "当前 ffmpeg 来自受管版本，重新安装相同版本无法启用 "
                        "VideoToolbox；请手动检查 ffmpeg 编码器支持。"
                    ),
                )
            else:
                repair = _repair_entry(
                    "install_tool", "安装受管 ffmpeg", target="ffmpeg"
                )
        elif name == "cuda":
            repair = _repair_entry(
                "manual",
                "手动检查 CUDA",
                hint=(
                    "CUDA 检测失败，请检查显卡驱动与 CTranslate2 安装，"
                    "或手动处理后重试。"
                ),
            )
        elif name == "nvenc":
            repair = _repair_entry(
                "manual",
                "手动检查 NVENC",
                hint=(
                    "已检测到可用 CUDA 设备，但 ffmpeg 未提供 h264_nvenc 编码器；"
                    "请安装或更新支持 NVENC 的 ffmpeg，或手动处理后重试。"
                ),
            )
        else:
            repair = _repair_entry("manual", "手动修复", hint="无法自动修复，请手动处理后重试。")
        check["repair"] = repair


def collect_checks(
    settings: Settings,
    *,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    font_dirs: Sequence[Path] | None = None,
    registry_entries: Sequence[tuple[str, str]] | None = None,
    cuda_probe: Callable[[], bool] | None = None,
    ytdlp_probe: Callable[[], tuple[bool, str]] | None = None,
    disk_usage_probe: Callable[[Path], DiskUsage] | None = None,
    memory_probe: Callable[[], MemoryStatus] | None = None,
    probe_snapshot: ProbeSnapshot | None = None,
    probe_executor: Executor | None = None,
) -> dict[str, Any]:
    """Collect environment checks without raising on missing tools.

    Required checks are ffmpeg, ffprobe, libass, libx264, yt-dlp, a writable
    data directory, free disk, available memory and a CJK font; they decide
    ``ok``. CPU, CUDA, NVENC and VideoToolbox are optional capability reports;
    checks carry ``applicable`` (platform/hardware applicability) and ``repair``
    metadata (actionable repair or manual hint for failed applicable checks).

    Independent probes (ffmpeg/ffprobe versions, filters, encoders, yt-dlp and
    CUDA) run concurrently on a thread pool while checks are assembled in a
    deterministic order; callers may inject ``probe_executor``.  Probe results
    are recorded in ``probe_snapshot`` so the status builder can reuse them
    without spawning the tools a second time.  The managed font directory
    ``<data>/fonts`` is always appended to the scanned font directories.
    """

    run = runner or subprocess.run
    cuda_check = cuda_probe or _cuda_probe
    disk_check = disk_usage_probe or _disk_usage_probe
    memory_check = memory_probe or _memory_probe
    snapshot = probe_snapshot if probe_snapshot is not None else ProbeSnapshot()
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    resolved_platform = platform or sys.platform
    platform_key = _platform_key(resolved_platform)
    is_darwin = platform_key == "darwin"

    ffmpeg_res = resolve_ffmpeg(settings, env=env)
    ffprobe_res = resolve_ffprobe(settings, env=env)
    ytdlp_res = resolve_ytdlp(settings, env=env)

    owns_executor = probe_executor is None
    executor: Executor = (
        probe_executor
        if probe_executor is not None
        else ThreadPoolExecutor(max_workers=6, thread_name_prefix="vidtrans-probe")
    )
    submitted = 0
    try:
        ffmpeg_future = executor.submit(
            _probe_binary_version, run, "ffmpeg", ffmpeg_res.command
        )
        submitted += 1
        ffprobe_future = executor.submit(
            _probe_binary_version, run, "ffprobe", ffprobe_res.command
        )
        submitted += 1
        filters_future = encoders_future = None
        if ffmpeg_res.command:
            filters_future = executor.submit(probe_filters, ffmpeg_res.command, runner=run)
            submitted += 1
            encoders_future = executor.submit(probe_encoders, ffmpeg_res.command, runner=run)
            submitted += 1
        ytdlp_future = executor.submit(_ytdlp_probe_result, ytdlp_probe, ytdlp_res, run)
        submitted += 1
        cuda_future = executor.submit(_cuda_probe_result, cuda_check)
        submitted += 1

        ffmpeg_ok, ffmpeg_value, ffmpeg_detail = ffmpeg_future.result()
        ffprobe_ok, ffprobe_value, ffprobe_detail = ffprobe_future.result()
        if filters_future is not None and encoders_future is not None:
            libass_ok, libass_message = filters_future.result()
            encoders, encoder_error = encoders_future.result()
        else:
            libass_ok, libass_message = False, (ffmpeg_detail or ffmpeg_value)
            encoders, encoder_error = None, (ffmpeg_detail or ffmpeg_value)
        ytdlp_ok, ytdlp_value, ytdlp_detail = ytdlp_future.result()
        cuda_ok, cuda_value, cuda_detail, cuda_probe_failed = cuda_future.result()
    finally:
        if owns_executor:
            executor.shutdown(wait=True)
    # nvenc applies only when a usable CUDA GPU is detected, independent of
    # whether ffmpeg lists the encoder (so "GPU present, encoder missing" is an
    # applicable optional failure rather than hidden).  A CUDA probe exception
    # surfaces as an applicable failure too, while a clean "no device" result
    # stays non-applicable.
    nvenc_applicable = cuda_ok
    cuda_applicable = cuda_ok or cuda_probe_failed

    snapshot.probe_count = submitted
    snapshot.tools["ffmpeg"] = _tool_probe(
        "ffmpeg", ffmpeg_ok, ffmpeg_value, ffmpeg_detail, ffmpeg_res
    )
    snapshot.tools["ffprobe"] = _tool_probe(
        "ffprobe", ffprobe_ok, ffprobe_value, ffprobe_detail, ffprobe_res
    )
    snapshot.tools["yt-dlp"] = _tool_probe(
        "yt-dlp", ytdlp_ok, ytdlp_value, ytdlp_detail, ytdlp_res
    )

    checks.append(
        _check(
            "ffmpeg",
            ffmpeg_ok,
            ffmpeg_value,
            label="ffmpeg",
            detail=ffmpeg_detail,
            path=ffmpeg_res.path,
            source=ffmpeg_res.source,
        )
    )
    checks.append(
        _check(
            "ffprobe",
            ffprobe_ok,
            ffprobe_value,
            label="ffprobe",
            detail=ffprobe_detail,
            path=ffprobe_res.path,
            source=ffprobe_res.source,
        )
    )

    if ffmpeg_res.command:
        checks.append(
            _check(
                "libass",
                libass_ok,
                libass_ok,
                label="libass",
                detail=libass_message,
                path=ffmpeg_res.path,
                source=ffmpeg_res.source,
            )
        )
        if encoders is None:
            encoder_detail = encoder_error or "ffmpeg encoders unavailable"
            checks.append(
                _check(
                    "libx264",
                    False,
                    False,
                    label="libx264",
                    detail=encoder_detail,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
            checks.append(
                _check(
                    "nvenc",
                    False,
                    False,
                    label="NVENC",
                    required=False,
                    applicable=nvenc_applicable,
                    detail=encoder_detail,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
            checks.append(
                _check(
                    "videotoolbox",
                    False,
                    False,
                    label="VideoToolbox",
                    required=False,
                    applicable=is_darwin,
                    detail=encoder_detail,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
        else:
            has_x264 = "libx264" in encoders
            has_nvenc = "h264_nvenc" in encoders
            has_videotoolbox = "h264_videotoolbox" in encoders
            checks.append(
                _check(
                    "libx264",
                    has_x264,
                    has_x264,
                    label="libx264",
                    detail="" if has_x264 else "libx264 encoder not listed",
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
            checks.append(
                _check(
                    "nvenc",
                    has_nvenc,
                    has_nvenc,
                    label="NVENC",
                    required=False,
                    applicable=nvenc_applicable,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
            checks.append(
                _check(
                    "videotoolbox",
                    has_videotoolbox,
                    has_videotoolbox,
                    label="VideoToolbox",
                    required=False,
                    applicable=is_darwin,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
    else:
        detail = ffmpeg_detail or ffmpeg_value
        checks.append(
            _check(
                "libass",
                False,
                False,
                label="libass",
                detail=detail,
                path=ffmpeg_res.path,
                source=ffmpeg_res.source,
            )
        )
        checks.append(
            _check(
                "libx264",
                False,
                False,
                label="libx264",
                detail=detail,
                path=ffmpeg_res.path,
                source=ffmpeg_res.source,
            )
        )
        checks.append(
            _check(
                "nvenc",
                False,
                False,
                label="NVENC",
                required=False,
                applicable=nvenc_applicable,
                detail=detail,
                path=ffmpeg_res.path,
                source=ffmpeg_res.source,
            )
        )
        checks.append(
            _check(
                "videotoolbox",
                False,
                False,
                label="VideoToolbox",
                required=False,
                applicable=is_darwin,
                detail=detail,
                path=ffmpeg_res.path,
                source=ffmpeg_res.source,
            )
        )

    checks.append(
        _check(
            "yt_dlp",
            ytdlp_ok,
            ytdlp_value,
            label="yt-dlp",
            detail=ytdlp_detail,
            path=ytdlp_res.path,
            source=ytdlp_res.source,
        )
    )

    try:
        settings.ensure_dirs()
        fd, probe_name = tempfile.mkstemp(prefix=".write-test-", dir=settings.data_path)
        os.close(fd)
        Path(probe_name).unlink()
        data_ok = True
        data_value: Any = str(settings.data_path)
        data_detail = ""
    except OSError as exc:
        data_ok = False
        data_value = str(exc)
        data_detail = str(exc)
    checks.append(
        _check(
            "data_dir_writable",
            data_ok,
            data_value,
            label="Data directory",
            detail=data_detail,
            path=str(settings.data_path),
            source=_host_source(data_ok),
        )
    )

    probe_path = settings.data_path
    while not probe_path.exists() and probe_path != probe_path.parent:
        probe_path = probe_path.parent
    try:
        total, _used, free = disk_check(probe_path)
        disk_ok = free >= MIN_FREE_DISK_BYTES
        disk_value: Any = {
            "path": str(probe_path),
            "free_bytes": int(free),
            "total_bytes": int(total),
            "required_bytes": MIN_FREE_DISK_BYTES,
        }
        disk_detail = ""
    except OSError as exc:
        disk_ok = False
        disk_value = str(exc)
        disk_detail = str(exc)
    checks.append(
        _check(
            "disk",
            disk_ok,
            disk_value,
            label="Disk space",
            detail=disk_detail,
            path=str(probe_path),
            source=_host_source(disk_ok),
        )
    )

    try:
        total_memory, available_memory = memory_check()
        memory_ok = available_memory >= MIN_AVAILABLE_MEMORY_BYTES
        memory_value: Any = {
            "available_bytes": int(available_memory),
            "total_bytes": int(total_memory),
            "required_bytes": MIN_AVAILABLE_MEMORY_BYTES,
        }
        memory_detail = ""
    except Exception as exc:  # noqa: BLE001 - psutil may fail on unusual platforms
        memory_ok = False
        memory_value = str(exc)
        memory_detail = str(exc)
    checks.append(
        _check(
            "memory",
            memory_ok,
            memory_value,
            label="Memory",
            detail=memory_detail,
            path=None,
            source=_host_source(memory_ok),
        )
    )

    requested_font = settings.font_name
    font_match, managed_font_problem = _resolve_font_match(
        settings,
        platform=platform,
        font_dirs=font_dirs,
        registry_entries=registry_entries,
    )
    fallback = bool(font_match and font_match.family != requested_font)
    if fallback and font_match:
        warnings.append(
            f"Configured font '{requested_font}' not found; falling back to '{font_match.family}'."
        )
    if font_match is None:
        font_detail = (
            f"managed font invalid: {managed_font_problem}"
            if managed_font_problem
            else f"font not found: {requested_font}"
        )
    else:
        font_detail = ""
    checks.append(
        _check(
            "font",
            font_match is not None,
            {
                "configured": requested_font,
                "found": font_match.family if font_match else None,
                "path": font_match.path if font_match else None,
                "fallback": fallback,
            },
            label="CJK font",
            detail=font_detail,
            path=font_match.path if font_match else None,
            source=_host_source(font_match is not None),
        )
    )

    # Optional CPU report for local ASR thread defaults (leave one core for the
    # OS/UI; never part of the required gate).
    logical_cores = os.cpu_count() or 1
    checks.append(
        _check(
            "cpu",
            True,
            {
                "logical_cores": logical_cores,
                "recommended_threads": max(1, logical_cores - 1),
            },
            label="CPU",
            required=False,
            detail="",
            path=None,
            source="system",
        )
    )

    checks.append(
        _check(
            "cuda",
            cuda_ok,
            cuda_value,
            label="CUDA",
            required=False,
            applicable=cuda_applicable,
            detail=cuda_detail,
            path=None,
            source=_host_source(cuda_ok),
        )
    )

    _attach_repair_metadata(
        checks,
        platform_key=platform_key,
        ffmpeg_source=ffmpeg_res.source,
        ffprobe_source=ffprobe_res.source,
        ytdlp_source=ytdlp_res.source,
    )
    required_failures = [
        item["name"]
        for item in checks
        if item["required"] and item["applicable"] and not item["ok"]
    ]
    return {
        "ok": not required_failures,
        "required_failures": required_failures,
        "warnings": warnings,
        "checks": checks,
    }


def _run_check(settings: Settings) -> int:
    """Run the environment check, print a JSON report and return the exit code."""

    report = collect_checks(settings)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def _hash_password() -> int:
    """Print an Argon2id hash for VIDTRANS_AUTH_PASSWORD_HASH."""

    from argon2 import PasswordHasher

    password = getpass.getpass("New password: ")
    if not password:
        print("password must not be empty", file=sys.stderr)
        return 2
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        print("passwords do not match", file=sys.stderr)
        return 2
    print(PasswordHasher().hash(password))
    return 0


def _serve(args: argparse.Namespace) -> int:
    """Start the API (with embedded worker unless --no-worker)."""

    import uvicorn

    overrides: dict[str, object] = {}
    if args.host:
        overrides["host"] = args.host
    if args.port:
        overrides["port"] = args.port
    settings = load_settings(**overrides)
    from vidtrans.api.app import create_app

    app = create_app(settings)
    if not args.no_worker:
        # Task 11 wires WorkerLoop into the app lifecycle.
        from vidtrans.worker import maybe_start_embedded_worker

        maybe_start_embedded_worker(app, settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser (also imported by tests)."""

    parser = argparse.ArgumentParser(prog="vidtrans", description="Video Translator")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the web API")
    serve.add_argument("--host", help="bind address (default from settings)")
    serve.add_argument("--port", type=int, help="port (default from settings)")
    serve.add_argument("--no-worker", action="store_true", help="API only; run worker separately")
    serve.set_defaults(func=_serve)

    worker = sub.add_parser("worker", help="run the background worker")
    worker.set_defaults(func=lambda _args: _run_worker())

    check = sub.add_parser(
        "check",
        help="check ffmpeg, libass, fonts, yt-dlp, disk/memory and optional GPU encoders",
    )
    check.set_defaults(func=lambda _args: _run_check(load_settings()))

    hash_password = sub.add_parser("hash-password", help="generate an Argon2 password hash")
    hash_password.set_defaults(func=lambda _args: _hash_password())

    # Hidden command used by the frozen sidecar instead of ``python -m yt_dlp``.
    # A NUL prefix_chars disables argparse option handling so every argument
    # (including --version, -J, --cookies, ...) is forwarded verbatim.
    hidden = sub.add_parser(
        "_ytdlp",
        add_help=False,
        prefix_chars="\x00",
    )
    hidden.add_argument("args", nargs=argparse.REMAINDER)
    hidden.set_defaults(func=_run_ytdlp)
    # Keep the hidden command out of `--help` and the usage choices list.
    actions = getattr(sub, "_choices_actions", None)
    if isinstance(actions, list):
        visible = [action for action in actions if getattr(action, "dest", None) != "_ytdlp"]
        sub._choices_actions = visible  # type: ignore[attr-defined]
        if visible:
            sub.metavar = "{" + ",".join(a.dest for a in visible) + "}"  # type: ignore[attr-defined]
    return parser


def _run_ytdlp(args: argparse.Namespace) -> int:
    """Run the bundled yt-dlp module, forwarding CLI arguments unchanged.

    ``yt_dlp.main`` terminates via ``SystemExit``; that exit status is mapped
    to the CLI return code (string errors are printed to stderr and map to 1).
    """

    from yt_dlp import main as yt_dlp_main

    try:
        result = yt_dlp_main(list(args.args))
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        if code:
            print(str(code), file=sys.stderr)
        return 1
    return int(result) if isinstance(result, int) else 0


def _run_worker() -> int:
    """Run the standalone worker."""

    from vidtrans.worker import run_worker_forever

    settings = load_settings()
    run_worker_forever(settings)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""

    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vidtrans import __version__
from vidtrans.config import Settings, load_settings
from vidtrans.runtime.resolver import (
    probe_encoders,
    probe_filters,
    probe_version,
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
    """Resolve yt-dlp and execute its ``--version`` command.

    Returns:
        ``(ok, version_or_error)``; this executes the resolved runner instead
        of only checking that the ``yt_dlp`` Python module is importable.
    """

    resolved = resolve_ytdlp(settings, env=env)
    if not resolved.command:
        return False, resolved.message or "yt-dlp not found"
    ok, version, message = probe_version("yt-dlp", resolved.command, runner=runner)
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
) -> dict[str, Any]:
    """Build one environment check entry (name/label/ok/required/value/...)."""

    return {
        "name": name,
        "label": label or name,
        "ok": bool(ok),
        "required": required,
        "value": value,
        "detail": detail,
        "path": path,
        "source": source or ("path" if ok else "missing"),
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
) -> dict[str, Any]:
    """Collect environment checks without raising on missing tools.

    Required checks are ffmpeg, ffprobe, libass, libx264, yt-dlp, a writable
    data directory, free disk, available memory and a CJK font; they decide
    ``ok``. CPU, CUDA, NVENC and VideoToolbox are optional capability reports.
    Binaries are resolved through :mod:`vidtrans.runtime.resolver` and the
    resolved yt-dlp is executed (``--version``) instead of only checking that
    the Python module is importable.
    """

    run = runner or subprocess.run
    cuda_check = cuda_probe or _cuda_probe
    disk_check = disk_usage_probe or _disk_usage_probe
    memory_check = memory_probe or _memory_probe
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    ffmpeg_res = resolve_ffmpeg(settings, env=env)
    ffprobe_res = resolve_ffprobe(settings, env=env)
    ffmpeg_ok, ffmpeg_value, ffmpeg_detail = _probe_binary_version(
        run, "ffmpeg", ffmpeg_res.command
    )
    ffprobe_ok, ffprobe_value, ffprobe_detail = _probe_binary_version(
        run, "ffprobe", ffprobe_res.command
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
        libass_ok, libass_message = probe_filters(ffmpeg_res.command, runner=run)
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
        encoders, encoder_error = probe_encoders(ffmpeg_res.command, runner=run)
        if encoders is None:
            detail = encoder_error or "ffmpeg encoders unavailable"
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
                    detail=detail,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
        else:
            has_x264 = "libx264" in encoders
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
                    "h264_nvenc" in encoders,
                    "h264_nvenc" in encoders,
                    label="NVENC",
                    required=False,
                    path=ffmpeg_res.path,
                    source=ffmpeg_res.source,
                )
            )
            checks.append(
                _check(
                    "videotoolbox",
                    "h264_videotoolbox" in encoders,
                    "h264_videotoolbox" in encoders,
                    label="VideoToolbox",
                    required=False,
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
                detail=detail,
                path=ffmpeg_res.path,
                source=ffmpeg_res.source,
            )
        )

    ytdlp_res = resolve_ytdlp(settings, env=env)
    if ytdlp_probe is not None:
        ytdlp_ok, ytdlp_value = ytdlp_probe()
        ytdlp_detail = "" if ytdlp_ok else str(ytdlp_value)
    elif not ytdlp_res.command:
        ytdlp_ok = False
        ytdlp_value = ytdlp_res.message or "yt-dlp not found"
        ytdlp_detail = str(ytdlp_value)
    else:
        ytdlp_ok, ytdlp_version, ytdlp_message = probe_version(
            "yt-dlp", ytdlp_res.command, runner=run
        )
        if ytdlp_ok and ytdlp_version:
            ytdlp_value = ytdlp_version
            ytdlp_detail = ""
        else:
            ytdlp_ok = False
            ytdlp_value = ytdlp_message or "yt-dlp failed"
            ytdlp_detail = str(ytdlp_value)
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
    font_match = find_installed_font(
        requested_font,
        platform=platform,
        font_dirs=font_dirs,
        registry_entries=registry_entries,
    )
    fallback = bool(font_match and font_match.family != requested_font)
    if fallback and font_match:
        warnings.append(
            f"Configured font '{requested_font}' not found; falling back to '{font_match.family}'."
        )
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
            detail="" if font_match else f"font not found: {requested_font}",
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

    try:
        cuda_available = bool(cuda_check())
        cuda_value: Any = cuda_available
        cuda_detail = ""
    except Exception as exc:  # noqa: BLE001 - detection must never crash the check
        cuda_available = False
        cuda_value = str(exc)
        cuda_detail = str(exc)
    checks.append(
        _check(
            "cuda",
            cuda_available,
            cuda_value,
            label="CUDA",
            required=False,
            detail=cuda_detail,
            path=None,
            source=_host_source(cuda_available),
        )
    )

    required_failures = [item["name"] for item in checks if item["required"] and not item["ok"]]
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

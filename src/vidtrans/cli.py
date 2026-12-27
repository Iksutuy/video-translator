"""Command line entry point: serve, worker, check and password hashing."""

from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vidtrans import __version__
from vidtrans.config import Settings, load_settings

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


def _run_command(runner: Runner, args: list[str]) -> tuple[int | None, str, str]:
    """Run a probe command and return ``(returncode, stdout, stderr)``.

    A missing executable or timeout is reported as ``returncode=None`` with a
    human-readable error in stdout so checks never raise.
    """

    try:
        completed = runner(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_CHECK_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        return None, f"not found: {args[0]}", ""
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc), ""
    return int(completed.returncode), completed.stdout or "", completed.stderr or ""


def _probe_binary(runner: Runner, path: str | None) -> tuple[bool, Any]:
    """Return whether a configured/discovered binary runs, plus its value."""

    if not path:
        return False, "not found on PATH"
    code, stdout, stderr = _run_command(runner, [path, "-version"])
    if code == 0:
        return True, path
    return False, stderr.strip() or stdout.strip() or f"{path} exited with {code}"


def _parse_encoder_names(output: str) -> set[str]:
    """Extract encoder names from ``ffmpeg -encoders`` output."""

    names: set[str] = set()
    for line in output.splitlines():
        match = re.match(r"^\s*[A-Z.]{6}\s+(\S+)", line)
        if match:
            names.add(match.group(1))
    return names


def _has_filter(output: str, name: str) -> bool:
    """Return whether ``ffmpeg -filters`` lists a filter with the exact name."""

    pattern = re.compile(rf"^\s*[A-Z.]{{3}}\s+{re.escape(name)}\s")
    return any(pattern.match(line) for line in output.splitlines())


def _probe_filters(runner: Runner, ffmpeg: str) -> tuple[bool, Any]:
    """Check that ffmpeg's filter list contains the ``ass`` (libass) filter."""

    code, stdout, stderr = _run_command(runner, [ffmpeg, "-hide_banner", "-filters"])
    if code != 0:
        return False, stderr.strip() or stdout.strip() or f"ffmpeg exited with {code}"
    if _has_filter(stdout, "ass"):
        return True, True
    return False, "ass filter not listed"


def _probe_encoders(runner: Runner, ffmpeg: str) -> tuple[set[str], Any]:
    """Return available encoder names and an optional error message."""

    code, stdout, stderr = _run_command(runner, [ffmpeg, "-hide_banner", "-encoders"])
    if code != 0:
        return set(), stderr.strip() or stdout.strip() or f"ffmpeg exited with {code}"
    return _parse_encoder_names(stdout), None


def _disk_usage_probe(path: Path) -> DiskUsage:
    """Return ``(total, used, free)`` bytes for the filesystem holding ``path``."""

    usage = shutil.disk_usage(path)
    return int(usage.total), int(usage.used), int(usage.free)


def _memory_probe() -> MemoryStatus:
    """Return ``(total, available)`` physical memory in bytes."""

    import psutil

    info = psutil.virtual_memory()
    return int(info.total), int(info.available)


def _ytdlp_probe() -> tuple[bool, str]:
    """Return whether yt-dlp is importable and its installed version."""

    try:
        spec = importlib.util.find_spec("yt_dlp")
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        return False, "not installed"
    try:
        from importlib.metadata import version

        return True, version("yt-dlp")
    except Exception:  # noqa: BLE001 - frozen builds may lack distribution metadata
        return True, "installed"


def _cuda_probe() -> bool:
    """Return whether CTranslate2 reports a usable CUDA device."""

    from vidtrans.infra.device import detect_cuda

    try:
        return bool(detect_cuda())
    except Exception:  # noqa: BLE001 - GPU detection must never crash the check
        return False


def _check(name: str, ok: bool, value: Any, *, required: bool = True) -> dict[str, Any]:
    """Build one check entry for the JSON report."""

    return {"name": name, "ok": bool(ok), "required": required, "value": value}


def collect_checks(
    settings: Settings,
    *,
    runner: Runner | None = None,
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
    ``ok``. CUDA, NVENC and VideoToolbox are optional capability reports.
    """

    run = runner or subprocess.run
    cuda_check = cuda_probe or _cuda_probe
    ytdlp_check = ytdlp_probe or _ytdlp_probe
    disk_check = disk_usage_probe or _disk_usage_probe
    memory_check = memory_probe or _memory_probe
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    ffmpeg = settings.ffmpeg_path
    ffprobe = settings.ffprobe_path
    ffmpeg_ok, ffmpeg_value = _probe_binary(run, ffmpeg)
    ffprobe_ok, ffprobe_value = _probe_binary(run, ffprobe)
    checks.append(_check("ffmpeg", ffmpeg_ok, ffmpeg_value))
    checks.append(_check("ffprobe", ffprobe_ok, ffprobe_value))

    if ffmpeg:
        libass_ok, libass_value = _probe_filters(run, ffmpeg)
        checks.append(_check("libass", libass_ok, libass_value))
        encoders, encoder_error = _probe_encoders(run, ffmpeg)
        if encoder_error is not None:
            checks.append(_check("libx264", False, encoder_error))
            checks.append(_check("nvenc", False, encoder_error, required=False))
            checks.append(_check("videotoolbox", False, encoder_error, required=False))
        else:
            checks.append(_check("libx264", "libx264" in encoders, "libx264" in encoders))
            checks.append(
                _check("nvenc", "h264_nvenc" in encoders, "h264_nvenc" in encoders, required=False)
            )
            checks.append(
                _check(
                    "videotoolbox",
                    "h264_videotoolbox" in encoders,
                    "h264_videotoolbox" in encoders,
                    required=False,
                )
            )
    else:
        checks.append(_check("libass", False, ffmpeg_value))
        checks.append(_check("libx264", False, ffmpeg_value))
        checks.append(_check("nvenc", False, ffmpeg_value, required=False))
        checks.append(_check("videotoolbox", False, ffmpeg_value, required=False))

    ytdlp_ok, ytdlp_value = ytdlp_check()
    checks.append(_check("yt_dlp", ytdlp_ok, ytdlp_value))

    try:
        settings.ensure_dirs()
        fd, probe_name = tempfile.mkstemp(prefix=".write-test-", dir=settings.data_path)
        os.close(fd)
        Path(probe_name).unlink()
        data_ok = True
        data_value: Any = str(settings.data_path)
    except OSError as exc:
        data_ok = False
        data_value = str(exc)
    checks.append(_check("data_dir_writable", data_ok, data_value))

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
    except OSError as exc:
        disk_ok = False
        disk_value = str(exc)
    checks.append(_check("disk", disk_ok, disk_value))

    try:
        total_memory, available_memory = memory_check()
        memory_ok = available_memory >= MIN_AVAILABLE_MEMORY_BYTES
        memory_value: Any = {
            "available_bytes": int(available_memory),
            "total_bytes": int(total_memory),
            "required_bytes": MIN_AVAILABLE_MEMORY_BYTES,
        }
    except Exception as exc:  # noqa: BLE001 - psutil may fail on unusual platforms
        memory_ok = False
        memory_value = str(exc)
    checks.append(_check("memory", memory_ok, memory_value))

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
        )
    )

    try:
        cuda_available = bool(cuda_check())
        cuda_value: Any = cuda_available
    except Exception as exc:  # noqa: BLE001 - detection must never crash the check
        cuda_available = False
        cuda_value = str(exc)
    checks.append(_check("cuda", cuda_available, cuda_value, required=False))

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
    return parser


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

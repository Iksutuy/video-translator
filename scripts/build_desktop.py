#!/usr/bin/env python3
"""Build the unified desktop release (Electron + frozen Python backend + ffmpeg).

Run on each target OS (or in the release workflow matrix):

    python scripts/build_desktop.py --platform linux
    python scripts/build_desktop.py --platform win
    python scripts/build_desktop.py --platform mac

Steps: build the SPA, freeze the backend with PyInstaller, fetch bundled
ffmpeg/ffprobe, then package the Electron shell with electron-builder.  Use
``--ffmpeg-source`` to copy local binaries during development and
``--electron-args --dir`` to build an unpacked app for smoke testing.

The script is intentionally plain Python (no extra dependencies) and uses
``uv``/``pnpm`` already required by the project.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
RESOURCES = DESKTOP / "build-resources"
PACKAGING = ROOT / "packaging"


def platform_key(value: str) -> str:
    """Normalize CLI/current platform to linux|win|mac."""

    if value in {"linux", "win", "mac"}:
        return value
    if value.startswith("win"):
        return "win"
    if value == "darwin":
        return "mac"
    return "linux"


def run(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    """Run a build command and fail loudly."""

    print(f"\n$ {' '.join(command)}", flush=True)
    merged = os.environ.copy()
    if env:
        merged.update(env)
    subprocess.run(command, cwd=cwd, env=merged, check=True)


def run_pnpm(args: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    """Run pnpm portably (uses pnpm.cmd on Windows)."""

    pnpm = "pnpm.cmd" if os.name == "nt" else "pnpm"
    run([pnpm, *args], cwd=cwd, env=env)


def copy_tree(source: Path, destination: Path) -> None:
    """Replace destination with source."""

    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)


def build_web(skip_install: bool) -> None:
    if not skip_install:
        run_pnpm(["install", "--frozen-lockfile"], cwd=ROOT / "web")
    run_pnpm(["build"], cwd=ROOT / "web")
    if not (ROOT / "web" / "dist" / "index.html").is_file():
        raise RuntimeError("web build did not produce web/dist/index.html")


def build_backend() -> Path:
    run(
        [
            "uv",
            "run",
            "--group",
            "build",
            "pyinstaller",
            "--clean",
            "--noconfirm",
            "--distpath",
            str(PACKAGING / "dist"),
            "--workpath",
            str(PACKAGING / "build"),
            str(PACKAGING / "vidtrans-backend.spec"),
        ]
    )
    backend_dir = PACKAGING / "dist" / "vidtrans-backend"
    executable = backend_dir / ("vidtrans-backend.exe" if os.name == "nt" else "vidtrans-backend")
    if not executable.is_file():
        raise RuntimeError(f"PyInstaller did not produce {executable}")
    return backend_dir


def prepare_resources(args: argparse.Namespace) -> None:
    resources = RESOURCES
    resources.mkdir(parents=True, exist_ok=True)
    if not args.skip_backend:
        backend_dir = build_backend()
        copy_tree(backend_dir, resources / "backend")
    elif not (resources / "backend").is_dir():
        raise RuntimeError(
            "desktop/build-resources/backend is missing; run without --skip-backend first"
        )

    if not (ROOT / "web" / "dist" / "index.html").is_file():
        raise RuntimeError("web/dist is missing; build the frontend first")
    copy_tree(ROOT / "web" / "dist", resources / "web" / "dist")

    if not args.skip_ffmpeg:
        fetch_args = [
            sys.executable,
            str(ROOT / "scripts" / "fetch_ffmpeg.py"),
            "--platform",
            args.platform,
            "--dest",
            str(resources / "ffmpeg"),
        ]
        if args.ffmpeg_source:
            fetch_args.extend(["--source-dir", str(args.ffmpeg_source.resolve())])
        if args.force_ffmpeg:
            fetch_args.append("--force")
        run(fetch_args)
    elif not (resources / "ffmpeg").is_dir():
        raise RuntimeError("desktop/build-resources/ffmpeg is missing; run without --skip-ffmpeg")

    # Keep license/notice files next to the packaged resources as well.
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        source = ROOT / name
        if source.is_file():
            shutil.copy2(source, resources / name)


def build_electron(args: argparse.Namespace) -> None:
    if not args.skip_install:
        run_pnpm(["install", "--frozen-lockfile"], cwd=DESKTOP)
    run_pnpm(["build"], cwd=DESKTOP)
    command = ["exec", "electron-builder", f"--{args.platform}", "--publish", "never"]
    if args.electron_args:
        command.extend(args.electron_args)
    run_pnpm(command, cwd=DESKTOP, env={"CSC_IDENTITY_AUTO_DISCOVERY": "false"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--platform",
        choices=["linux", "win", "mac"],
        default=platform_key(sys.platform),
    )
    parser.add_argument("--skip-web", action="store_true", help="reuse existing web/dist")
    parser.add_argument("--skip-backend", action="store_true", help="reuse frozen backend")
    parser.add_argument("--skip-ffmpeg", action="store_true", help="reuse downloaded ffmpeg")
    parser.add_argument("--skip-electron", action="store_true", help="stop after preparing resources")
    parser.add_argument("--skip-install", action="store_true", help="skip pnpm install steps")
    parser.add_argument("--ffmpeg-source", type=Path, help="copy ffmpeg/ffprobe from this directory")
    parser.add_argument("--force-ffmpeg", action="store_true", help="replace existing bundled ffmpeg")
    parser.add_argument(
        "--electron-args",
        nargs=argparse.REMAINDER,
        default=[],
        help="extra electron-builder args (e.g. --dir for unpacked smoke build)",
    )
    args = parser.parse_args(argv)

    if not args.skip_web:
        build_web(args.skip_install)
    prepare_resources(args)
    if not args.skip_electron:
        build_electron(args)
        release = DESKTOP / "release"
        if release.is_dir():
            print("\nArtifacts:")
            for artifact in sorted(release.iterdir()):
                if artifact.is_file():
                    print(f"  {artifact}  ({artifact.stat().st_size // (1024 * 1024)} MiB)")
    print("\nDesktop release build finished.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Fetch and validate release ffmpeg/ffprobe binaries.

The desktop release bundles ffmpeg/ffprobe so end users do not install media
tools separately.  Sources are pinned:

* All platforms: ``ffmpeg-static`` b6.1.1 (GPL static FFmpeg with libass and
  libx264; linux-x64, win32-x64 and darwin-arm64) plus ``ffprobe-static`` 3.1.0.

Run on the target OS in CI, or pass ``--source-dir`` during local builds to
copy already-installed binaries.  The script verifies the ``ass`` filter,
``libx264`` encoder and ``ffprobe -version`` whenever the target matches the
current platform.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / "desktop" / "build-resources" / "ffmpeg"
FFMPEG_STATIC_VERSION = "b6.1.1"
FFMPEG_STATIC_BASE = (
    f"https://github.com/eugeneware/ffmpeg-static/releases/download/{FFMPEG_STATIC_VERSION}"
)
FFPROBE_STATIC_URL = "https://registry.npmjs.org/ffprobe-static/-/ffprobe-static-3.1.0.tgz"
FFMPEG_ASSET = {
    "linux": "ffmpeg-linux-x64",
    "win": "ffmpeg-win32-x64",
    "mac": "ffmpeg-darwin-arm64",
}
FFPROBE_MEMBER = {
    "linux": "package/bin/linux/x64/ffprobe",
    "win": "package/bin/win32/x64/ffprobe.exe",
    "mac": "package/bin/darwin/arm64/ffprobe",
}

@dataclass(frozen=True)
class Target:
    name: str
    exe_suffix: str
    ffmpeg_asset: str
    ffprobe_member: str
    ffmpeg_url: str
    ffprobe_url: str = FFPROBE_STATIC_URL
    ffmpeg_license_url: str = ""


TARGETS = {
    platform: Target(
        name=platform,
        exe_suffix=".exe" if platform == "win" else "",
        ffmpeg_asset=asset,
        ffprobe_member=FFPROBE_MEMBER[platform],
        ffmpeg_url=f"{FFMPEG_STATIC_BASE}/{asset}.gz",
        ffmpeg_license_url=f"{FFMPEG_STATIC_BASE}/{asset.removeprefix('ffmpeg-')}.LICENSE",
    )
    for platform, asset in FFMPEG_ASSET.items()
}

def current_platform() -> str:
    """Map ``sys.platform`` to a release platform key."""

    if sys.platform.startswith("win"):
        return "win"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path) -> None:
    """Download to a temporary file and move it into place."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + ".part")
    print(f"Downloading {url}", flush=True)
    with urllib.request.urlopen(url, timeout=120) as response, temp.open("wb") as out:
        total = int(response.headers.get("content-length") or 0)
        done = 0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done * 100 // total:3d}%  {done // (1024 * 1024)} MiB", end="", flush=True)
    print("", flush=True)
    temp.replace(destination)


def _find_named(extracted: Path, names: set[str]) -> Path | None:
    for path in extracted.rglob("*"):
        if path.is_file() and path.name.lower() in names:
            return path
    return None


def extract_release(platform: str, dest: Path, workdir: Path) -> tuple[Path, Path]:
    """Fetch ffmpeg (gzip) and ffprobe (npm tarball) from pinned releases."""

    target = TARGETS[platform]
    ffmpeg_gz = workdir / f"{target.ffmpeg_asset}.gz"
    ffprobe_tgz = workdir / "ffprobe-static-3.1.0.tgz"
    download(target.ffmpeg_url, ffmpeg_gz)
    download(target.ffprobe_url, ffprobe_tgz)
    dest.mkdir(parents=True, exist_ok=True)
    ffmpeg = dest / f"ffmpeg{target.exe_suffix}"
    ffprobe = dest / f"ffprobe{target.exe_suffix}"
    with gzip.open(ffmpeg_gz, "rb") as source, ffmpeg.open("wb") as output:
        shutil.copyfileobj(source, output)
    with tarfile.open(ffprobe_tgz) as bundle:
        member = bundle.getmember(target.ffprobe_member)
        extracted = bundle.extractfile(member)
        if extracted is None:
            raise RuntimeError(f"ffprobe-static tarball missing {target.ffprobe_member}")
        with ffprobe.open("wb") as output:
            shutil.copyfileobj(extracted, output)
        try:
            probe_license = bundle.extractfile("package/LICENSE")
            if probe_license is not None:
                with (dest / "FFPROBE_LICENSE.txt").open("wb") as output:
                    shutil.copyfileobj(probe_license, output)
        except KeyError:
            pass
    # Preserve the builder's license notice next to the binaries.
    try:
        license_tmp = workdir / "ffmpeg.LICENSE"
        download(target.ffmpeg_license_url, license_tmp)
        shutil.copy2(license_tmp, dest / "FFMPEG_LICENSE.txt")
    except Exception as exc:  # noqa: BLE001 - license file availability is non-fatal
        print(f"warning: could not download ffmpeg license: {exc}")
    return ffmpeg, ffprobe


def copy_local(source: Path, platform: str, dest: Path) -> tuple[Path, Path]:
    suffix = ".exe" if platform == "win" else ""
    source = source.resolve()
    ffmpeg = source / f"ffmpeg{suffix}"
    ffprobe = source / f"ffprobe{suffix}"
    if not ffmpeg.is_file() or not ffprobe.is_file():
        raise FileNotFoundError(f"expected {ffmpeg} and {ffprobe}")
    dest.mkdir(parents=True, exist_ok=True)
    target_ffmpeg = dest / ffmpeg.name
    target_ffprobe = dest / ffprobe.name
    shutil.copy2(ffmpeg, target_ffmpeg)
    shutil.copy2(ffprobe, target_ffprobe)
    return target_ffmpeg, target_ffprobe


def _run(binary: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(binary), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def validate(binaries: tuple[Path, Path], platform: str) -> None:
    """Verify bundled binaries expose the required features on the target."""

    ffmpeg, ffprobe = binaries
    for binary in binaries:
        if platform != "win":
            mode = binary.stat().st_mode
            binary.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    native = platform == current_platform()
    if not native:
        print(f"Skipping runtime validation for {platform} on {sys.platform}")
        return
    filters = _run(ffmpeg, ["-hide_banner", "-filters"])
    if filters.returncode != 0 or " ass " not in filters.stdout:
        raise RuntimeError("bundled ffmpeg does not expose the libass 'ass' filter")
    encoders = _run(ffmpeg, ["-hide_banner", "-encoders"])
    if encoders.returncode != 0 or "libx264" not in encoders.stdout:
        raise RuntimeError("bundled ffmpeg does not expose libx264")
    probe = _run(ffprobe, ["-version"])
    if probe.returncode != 0:
        raise RuntimeError("bundled ffprobe failed to run")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=sorted(TARGETS), default=current_platform())
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--source-dir", type=Path, help="copy local ffmpeg/ffprobe instead of downloading")
    parser.add_argument("--force", action="store_true", help="re-download/copy even if present")
    parser.add_argument("--no-validate", action="store_true")
    args = parser.parse_args(argv)
    platform = args.platform
    target = TARGETS[platform]
    dest: Path = args.dest
    suffix = target.exe_suffix
    ffmpeg = dest / f"ffmpeg{suffix}"
    ffprobe = dest / f"ffprobe{suffix}"
    if ffmpeg.is_file() and ffprobe.is_file() and not args.force:
        print(f"FFmpeg already present in {dest}")
    else:
        dest.mkdir(parents=True, exist_ok=True)
        if args.source_dir:
            ffmpeg, ffprobe = copy_local(args.source_dir, platform, dest)
        else:
            with tempfile.TemporaryDirectory(prefix="vidtrans-ffmpeg-") as work:
                ffmpeg, ffprobe = extract_release(platform, dest, Path(work))
    if not args.no_validate:
        validate((ffmpeg, ffprobe), platform)
    version = _run(ffmpeg, ["-version"])
    version_line = version.stdout.splitlines()[0] if version.returncode == 0 else "unknown"
    source = f"local:{args.source_dir.resolve()}" if args.source_dir else target.ffmpeg_url
    probe_source = f"local:{args.source_dir.resolve()}" if args.source_dir else target.ffprobe_url
    info = (
        f"platform={platform}\n"
        f"ffmpeg_version={version_line}\n"
        f"ffmpeg_source={source}\n"
        f"ffprobe_source={probe_source}\n"
        f"ffmpeg_sha256={sha256(ffmpeg)}\n"
        f"ffprobe_sha256={sha256(ffprobe)}\n"
    )
    (dest / "VERSION.txt").write_text(info, encoding="utf-8")
    notice = ROOT / "THIRD_PARTY_NOTICES.md"
    if notice.is_file():
        shutil.copy2(notice, dest / "THIRD_PARTY_NOTICES.md")
    print(f"FFmpeg ready: {ffmpeg} ({ffmpeg.stat().st_size // (1024 * 1024)} MiB), "
          f"{ffprobe} ({ffprobe.stat().st_size // (1024 * 1024)} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Fetch and validate release ffmpeg/ffprobe binaries.

The desktop release bundles ffmpeg/ffprobe so end users do not install media
tools separately.  Sources are pinned in :mod:`vidtrans.runtime.catalog`:

* All platforms: ``ffmpeg-static`` b6.1.1 (GPL static FFmpeg with libass and
  libx264; linux-x64, win32-x64 and darwin-arm64) providing both
  ``ffmpeg-<platform>.gz`` and ``ffprobe-<platform>.gz``.

Downloads are verified against the pinned SHA-256 digests before the
single-file gzip archives are decompressed.  Run on the target OS in CI, or
pass ``--source-dir`` during local builds to copy already-installed binaries.
The script verifies the ``ass`` filter, ``libx264`` encoder and
``ffprobe -version`` whenever the target matches the current platform.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from vidtrans.runtime.catalog import (  # noqa: E402
    FFMPEG_PLATFORMS,
    FFMPEG_VERSION,
    ffmpeg_license_url,
    get_release,
)

DEFAULT_DEST = ROOT / "desktop" / "build-resources" / "ffmpeg"


@dataclass(frozen=True)
class Target:
    """Pinned release assets for one build-script platform key."""

    name: str
    exe_suffix: str
    ffmpeg_asset: str
    ffprobe_asset: str
    ffmpeg_url: str
    ffprobe_url: str
    ffmpeg_sha256: str
    ffprobe_sha256: str
    ffmpeg_license_url: str


def _build_targets() -> dict[str, Target]:
    """Derive fetch targets from the pinned runtime catalog."""

    release = get_release("ffmpeg", FFMPEG_VERSION)
    if release is None:
        raise RuntimeError(f"ffmpeg catalog release {FFMPEG_VERSION} is missing")
    targets: dict[str, Target] = {}
    for name, platform_key in FFMPEG_PLATFORMS.items():
        assets = {asset.component: asset for asset in release.assets.get(platform_key, ())}
        ffmpeg_asset = assets.get("ffmpeg")
        ffprobe_asset = assets.get("ffprobe")
        if ffmpeg_asset is None or ffprobe_asset is None:
            raise RuntimeError(f"ffmpeg catalog assets missing for {platform_key}")
        targets[name] = Target(
            name=name,
            exe_suffix=".exe" if name == "win" else "",
            ffmpeg_asset=ffmpeg_asset.filename,
            ffprobe_asset=ffprobe_asset.filename,
            ffmpeg_url=ffmpeg_asset.url,
            ffprobe_url=ffprobe_asset.url,
            ffmpeg_sha256=ffmpeg_asset.sha256,
            ffprobe_sha256=ffprobe_asset.sha256,
            ffmpeg_license_url=ffmpeg_license_url(platform_key),
        )
    return targets


TARGETS = _build_targets()


def current_platform() -> str:
    """Map ``sys.platform`` to a release platform key."""

    if sys.platform.startswith("win"):
        return "win"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


def sha256(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path: Path, expected: str, label: str = "") -> None:
    """Verify a downloaded file against its pinned SHA-256 digest.

    Side effects:
        Removes ``path`` when the digest mismatches.

    Raises:
        RuntimeError: The digest does not match ``expected``.
    """

    actual = sha256(path)
    if actual.lower() != expected.lower():
        path.unlink(missing_ok=True)
        raise RuntimeError(
            f"{label or path.name} SHA-256 mismatch: expected {expected}, got {actual}"
        )


def download(url: str, destination: Path) -> None:
    """Download to a temporary file and move it into place."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + ".part")
    print(f"Downloading {url}", flush=True)
    try:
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
                    print(
                        f"\r  {done * 100 // total:3d}%  {done // (1024 * 1024)} MiB",
                        end="",
                        flush=True,
                    )
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    print("", flush=True)
    temp.replace(destination)


def extract_release(platform: str, dest: Path, workdir: Path) -> tuple[Path, Path]:
    """Fetch verified ffmpeg/ffprobe gzip assets and decompress both binaries."""

    target = TARGETS[platform]
    ffmpeg_gz = workdir / target.ffmpeg_asset
    ffprobe_gz = workdir / target.ffprobe_asset
    download(target.ffmpeg_url, ffmpeg_gz)
    verify_sha256(ffmpeg_gz, target.ffmpeg_sha256, target.ffmpeg_asset)
    download(target.ffprobe_url, ffprobe_gz)
    verify_sha256(ffprobe_gz, target.ffprobe_sha256, target.ffprobe_asset)

    dest.mkdir(parents=True, exist_ok=True)
    ffmpeg = dest / f"ffmpeg{target.exe_suffix}"
    ffprobe = dest / f"ffprobe{target.exe_suffix}"
    with gzip.open(ffmpeg_gz, "rb") as source, ffmpeg.open("wb") as output:
        shutil.copyfileobj(source, output)
    with gzip.open(ffprobe_gz, "rb") as source, ffprobe.open("wb") as output:
        shutil.copyfileobj(source, output)

    # Preserve the builder's license notice next to the binaries.
    try:
        license_tmp = workdir / "ffmpeg.LICENSE"
        download(target.ffmpeg_license_url, license_tmp)
        shutil.copy2(license_tmp, dest / "FFMPEG_LICENSE.txt")
    except Exception as exc:  # noqa: BLE001 - license file availability is non-fatal
        print(f"warning: could not download ffmpeg license: {exc}")
    return ffmpeg, ffprobe


def copy_local(source: Path, platform: str, dest: Path) -> tuple[Path, Path]:
    """Copy locally built/installed ffmpeg and ffprobe binaries into ``dest``."""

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
    """Run a binary with captured output and no shell."""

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
    """CLI entry point: fetch/copy, verify and validate ffmpeg + ffprobe."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=sorted(TARGETS), default=current_platform())
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument(
        "--source-dir", type=Path, help="copy local ffmpeg/ffprobe instead of downloading"
    )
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
    print(
        f"FFmpeg ready: {ffmpeg} ({ffmpeg.stat().st_size // (1024 * 1024)} MiB), "
        f"{ffprobe} ({ffprobe.stat().st_size // (1024 * 1024)} MiB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

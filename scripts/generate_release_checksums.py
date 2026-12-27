#!/usr/bin/env python3
"""Write ``SHA256SUMS-<platform>.txt`` for the desktop release artifacts.

Only files that the release workflow uploads are hashed: installers and
archives, electron-builder blockmaps and ``latest*.yml``/``latest*.yaml``
update manifests at the top level of the release directory.  Checksum files,
builder diagnostics, subdirectories and unrelated files are ignored.  The
output is sorted deterministically and uses relative filenames so it can be
verified with ``sha256sum -c`` from the directory containing the artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RELEASE_DIR = ROOT / "desktop" / "release"
PLATFORMS = ("linux", "win", "mac")
ARTIFACT_SUFFIXES = (
    ".exe",
    ".msi",
    ".zip",
    ".dmg",
    ".pkg",
    ".appimage",
    ".tar.gz",
    ".tar.xz",
    ".deb",
    ".rpm",
    ".7z",
    ".blockmap",
)
LATEST_MANIFEST_PATTERN = re.compile(r"latest.*\.(?:ya?ml)", re.IGNORECASE)
EXCLUDED_PREFIXES = ("builder-debug", "builder-effective-config", "sha256sums")


class ReleaseChecksumError(RuntimeError):
    """Raised when the release directory or artifacts cannot be checksummed."""


def current_platform() -> str:
    """Map ``sys.platform`` to a release platform key."""

    if sys.platform.startswith("win"):
        return "win"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


def is_release_artifact(path: Path) -> bool:
    """Return whether a top-level release entry is a publishable artifact."""

    if not path.is_file():
        return False
    name = path.name
    if name.startswith("."):
        return False
    lower = name.lower()
    if lower.startswith(EXCLUDED_PREFIXES) or lower.endswith((".sha256", ".sha256sum")):
        return False
    if lower.endswith(ARTIFACT_SUFFIXES):
        return True
    return LATEST_MANIFEST_PATTERN.fullmatch(name) is not None


def artifact_files(release_dir: Path) -> list[Path]:
    """Return the sorted top-level release artifacts in ``release_dir``."""

    if not release_dir.is_dir():
        raise ReleaseChecksumError(f"release directory not found: {release_dir}")
    artifacts = [entry for entry in release_dir.iterdir() if is_release_artifact(entry)]
    return sorted(artifacts, key=lambda path: (path.name.lower(), path.name))


def sha256_file(path: Path) -> str:
    """Return the lowercase SHA-256 hex digest of a file."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksum_path(release_dir: Path, platform: str) -> Path:
    """Return the checksum file path for a platform."""

    return release_dir / f"SHA256SUMS-{platform}.txt"


def generate_checksums(release_dir: Path, platform: str) -> Path:
    """Write the platform checksum file and return its path."""

    artifacts = artifact_files(release_dir)
    if not artifacts:
        raise ReleaseChecksumError(
            f"no release artifacts found in {release_dir}; expected installers, archives, "
            "blockmaps or latest*.yml files"
        )
    output = checksum_path(release_dir, platform)
    lines = [f"{sha256_file(artifact)}  {artifact.name}\n" for artifact in artifacts]
    output.write_text("".join(lines), encoding="utf-8", newline="\n")
    return output


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: generate checksums and exit 0/1."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release-dir",
        type=Path,
        default=DEFAULT_RELEASE_DIR,
        help="directory containing electron-builder output (default: desktop/release)",
    )
    parser.add_argument(
        "--platform",
        choices=PLATFORMS,
        default=current_platform(),
        help="platform suffix for SHA256SUMS-<platform>.txt",
    )
    args = parser.parse_args(argv)
    release_dir = args.release_dir.resolve()

    try:
        output = generate_checksums(release_dir, args.platform)
    except (ReleaseChecksumError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    lines = output.read_text(encoding="utf-8").splitlines()
    print(f"Wrote {output} ({len(lines)} artifacts)")
    for line in lines:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

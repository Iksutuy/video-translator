#!/usr/bin/env python3
"""Verify an unpacked desktop bundle before it is packaged or published.

The gate runs on each release platform after ``scripts/build_desktop.py``.  It
locates the unpacked app's ``resources`` directory under ``desktop/release``
(``linux-unpacked/resources``, ``win-unpacked/resources`` or
``mac*/**/Contents/Resources``), checks the bundled backend, web UI, ffmpeg,
ffprobe, license and third-party notices, then executes the frozen backend's
``--version`` and ``check`` commands with an isolated temporary data directory
and the bundled media tools.  ``check`` must report ``"ok": true``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RELEASE_DIR = ROOT / "desktop" / "release"
PLATFORMS = ("linux", "win", "mac")
BACKEND_NAME = "vidtrans-backend"
EXECUTABLE_LABELS = frozenset({"backend", "ffmpeg", "ffprobe"})
DEFAULT_TIMEOUT_SECONDS = 180.0
VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")


def read_manifest_version(root: Path = ROOT) -> str:
    """Read the release version from ``pyproject.toml`` for the bundle gate."""

    with (root / "pyproject.toml").open("rb") as handle:
        data = tomllib.load(handle)
    project = data.get("project")
    if not isinstance(project, dict):
        raise BundleVerificationError("pyproject.toml is missing a [project] table")
    version = project.get("version")
    if not isinstance(version, str) or not version.strip():
        raise BundleVerificationError("pyproject.toml is missing [project].version")
    return version.strip()


def normalize_version(value: str) -> str:
    """Accept ``v0.2.0`` or ``0.2.0`` and return the bare version."""

    return value.strip().lstrip("v")


class BundleVerificationError(RuntimeError):
    """Raised when the desktop bundle is incomplete or the backend check fails."""


def normalize_platform(value: str | None = None) -> str:
    """Normalize a CLI value or ``sys.platform`` to ``linux``, ``win`` or ``mac``."""

    raw = sys.platform if value is None else value
    lowered = raw.lower()
    if lowered in PLATFORMS:
        return lowered
    if lowered.startswith("win"):
        return "win"
    if lowered.startswith("darwin") or lowered in {"mac", "macos"}:
        return "mac"
    if lowered.startswith("linux"):
        return "linux"
    raise BundleVerificationError(f"unsupported platform: {raw!r} (expected linux, win or mac)")


def exe_suffix(platform: str) -> str:
    """Return the executable suffix for a target platform."""

    return ".exe" if platform == "win" else ""


def find_resources(release_dir: Path, platform: str) -> Path:
    """Locate the unpacked app's resources directory for a platform."""

    if platform == "linux":
        candidate = release_dir / "linux-unpacked" / "resources"
        if candidate.is_dir():
            return candidate
        raise BundleVerificationError(f"resources directory not found: {candidate}")
    if platform == "win":
        candidate = release_dir / "win-unpacked" / "resources"
        if candidate.is_dir():
            return candidate
        raise BundleVerificationError(f"resources directory not found: {candidate}")
    if platform == "mac":
        matches = sorted(
            path
            for path in release_dir.glob("mac*/**/Contents/Resources")
            if path.is_dir()
        )
        if not matches:
            raise BundleVerificationError(
                "resources directory not found for platform mac under "
                f"{release_dir} (expected mac*/**/Contents/Resources)"
            )
        if len(matches) > 1:
            listing = ", ".join(str(path) for path in matches)
            raise BundleVerificationError(
                f"multiple macOS resources directories found: {listing}"
            )
        return matches[0]
    raise BundleVerificationError(f"unsupported platform: {platform!r}")


def required_files(resources: Path, platform: str) -> dict[str, Path]:
    """Return ``label -> path`` for every file the bundle must contain."""

    suffix = exe_suffix(platform)
    return {
        "backend": resources / "backend" / f"{BACKEND_NAME}{suffix}",
        "web index": resources / "web" / "dist" / "index.html",
        "ffmpeg": resources / "ffmpeg" / f"ffmpeg{suffix}",
        "ffprobe": resources / "ffmpeg" / f"ffprobe{suffix}",
        "LICENSE": resources / "LICENSE",
        "third-party notices": resources / "THIRD_PARTY_NOTICES.md",
    }


def verify_files(resources: Path, platform: str) -> dict[str, Path]:
    """Check all required bundle files and return their paths."""

    files = required_files(resources, platform)
    errors: list[str] = []
    for label, path in files.items():
        if not path.is_file():
            errors.append(f"missing {label}: {path}")
            continue
        if path.stat().st_size == 0:
            errors.append(f"empty {label}: {path}")
            continue
        if (
            label in EXECUTABLE_LABELS
            and platform in {"linux", "mac"}
            and os.name != "nt"
            and not os.access(path, os.X_OK)
        ):
            errors.append(f"{label} is not executable: {path}")
    if errors:
        raise BundleVerificationError("; ".join(errors))
    return files


def build_backend_env(files: dict[str, Path], data_dir: Path) -> dict[str, str]:
    """Build an isolated environment pointing the backend at bundled resources."""

    env = os.environ.copy()
    for key in ("VIDTRANS_FFMPEG_BIN", "VIDTRANS_FFPROBE_BIN"):
        env.pop(key, None)
    env["VIDTRANS_DATA_DIR"] = str(data_dir)
    env["VIDTRANS_FFMPEG"] = str(files["ffmpeg"])
    env["VIDTRANS_FFPROBE"] = str(files["ffprobe"])
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _output_excerpt(stdout: str, stderr: str, limit: int = 2000) -> str:
    """Return a short, single-line excerpt of command output for error messages."""

    combined = "\n".join(part.strip() for part in (stdout, stderr) if part and part.strip())
    if len(combined) > limit:
        combined = combined[:limit] + "..."
    return combined


def _run_backend(
    command: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    """Run one backend command with a hard timeout and readable errors."""

    try:
        return subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise BundleVerificationError(
            f"command timed out after {timeout:g}s: {' '.join(command)}"
        ) from exc
    except OSError as exc:
        raise BundleVerificationError(
            f"failed to start {' '.join(command)}: {exc}"
        ) from exc


def parse_check_report(stdout: str, stderr: str) -> dict[str, Any]:
    """Parse the JSON report printed by ``vidtrans check``."""

    text = stdout.strip()
    report: Any
    try:
        report = json.loads(text)
    except json.JSONDecodeError as exc:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            excerpt = _output_excerpt(stdout, stderr)
            raise BundleVerificationError(
                f"backend check did not print valid JSON; output: {excerpt or '<empty>'}"
            ) from exc
        try:
            report = json.loads(text[start : end + 1])
        except json.JSONDecodeError as inner:
            excerpt = _output_excerpt(stdout, stderr)
            raise BundleVerificationError(
                f"backend check did not print valid JSON; output: {excerpt or '<empty>'}"
            ) from inner
    if not isinstance(report, dict):
        raise BundleVerificationError("backend check JSON report is not an object")
    return report


def _check_failure_details(report: dict[str, Any]) -> str:
    """Format required check failures from a ``vidtrans check`` report."""

    parts: list[str] = []
    failures = report.get("required_failures")
    if isinstance(failures, list) and failures:
        parts.append("required failures: " + ", ".join(str(name) for name in failures))
    checks = report.get("checks")
    if isinstance(checks, list):
        failed_checks = [
            check
            for check in checks
            if isinstance(check, dict)
            and check.get("required")
            and not check.get("ok")
        ]
        if failed_checks:
            details = "; ".join(
                f"{check.get('name')}={check.get('value')!r}" for check in failed_checks
            )
            parts.append(f"failed checks: {details}")
    return "; ".join(parts) or f"report ok={report.get('ok')!r}"


def run_backend_checks(
    files: dict[str, Path],
    data_dir: Path,
    *,
    timeout: float,
    expected_version: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Run ``--version`` and ``check`` against the bundled backend.

    Returns the version output and the parsed check report; raises
    :class:`BundleVerificationError` on any failure or timeout.
    """

    data_dir.mkdir(parents=True, exist_ok=True)
    env = build_backend_env(files, data_dir)
    backend = files["backend"]
    version_command = [str(backend), "--version"]
    version = _run_backend(version_command, env=env, cwd=data_dir, timeout=timeout)
    version_output = version.stdout.strip()
    if version.returncode != 0:
        excerpt = _output_excerpt(version.stdout, version.stderr)
        raise BundleVerificationError(
            f"backend --version failed with exit code {version.returncode}: "
            f"{excerpt or '<no output>'}"
        )
    if not version_output or VERSION_PATTERN.search(version_output) is None:
        raise BundleVerificationError(
            f"backend --version returned unexpected output: {version_output or '<empty>'}"
        )
    if expected_version is not None and normalize_version(version_output) != normalize_version(
        expected_version
    ):
        raise BundleVerificationError(
            f"backend --version is {version_output!r}, expected {expected_version!r}"
        )

    check_command = [str(backend), "check"]
    completed = _run_backend(check_command, env=env, cwd=data_dir, timeout=timeout)
    report = parse_check_report(completed.stdout, completed.stderr)
    if report.get("ok") is not True or completed.returncode != 0:
        details = _check_failure_details(report)
        excerpt = _output_excerpt(completed.stdout, completed.stderr)
        raise BundleVerificationError(
            f"backend check failed (exit code {completed.returncode}); {details}"
            + (f"; output: {excerpt}" if excerpt else "")
        )
    return version_output, report


def verify_bundle(
    release_dir: Path,
    platform: str,
    *,
    skip_run: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    expected_version: str | None = None,
) -> Path:
    """Run all bundle gates and return the located resources directory."""

    resources = find_resources(release_dir, platform)
    files = verify_files(resources, platform)
    print(f"Resources: {resources}")
    for label, path in files.items():
        print(f"  {label}: {path}")
    if skip_run:
        print("Skipping backend execution (--skip-run).")
        return resources

    expected = expected_version if expected_version is not None else read_manifest_version()
    with tempfile.TemporaryDirectory(prefix="vidtrans-bundle-verify-") as temp:
        data_dir = Path(temp) / "data"
        version_output, report = run_backend_checks(
            files, data_dir, timeout=timeout, expected_version=expected
        )
    print(f"  backend --version: {version_output}")
    print(f"  backend check: ok={report.get('ok')}")
    return resources


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: verify the bundle and exit 0/1."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--platform",
        choices=PLATFORMS,
        default=normalize_platform(),
        help="target platform of the unpacked bundle (default: current platform)",
    )
    parser.add_argument(
        "--release-dir",
        type=Path,
        default=DEFAULT_RELEASE_DIR,
        help="directory containing electron-builder output (default: desktop/release)",
    )
    parser.add_argument(
        "--skip-run",
        action="store_true",
        help="only verify bundled files; do not execute the frozen backend",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="timeout in seconds for each backend command (default: 180)",
    )
    parser.add_argument(
        "--expected-version",
        default=None,
        help="expected backend version (default: [project].version from pyproject.toml)",
    )
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    release_dir = args.release_dir.resolve()

    try:
        resources = verify_bundle(
            release_dir,
            args.platform,
            skip_run=args.skip_run,
            timeout=args.timeout,
            expected_version=args.expected_version,
        )
    except (BundleVerificationError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Desktop bundle verification passed ({args.platform}): {resources}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

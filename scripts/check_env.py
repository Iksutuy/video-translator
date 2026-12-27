#!/usr/bin/env python3
"""Run ``vidtrans check`` from a source checkout or CI.

Prefers ``uv run vidtrans check`` so the project virtualenv is used. When uv is
not installed it falls back to ``<python> -m vidtrans.cli check`` (preferring an
existing ``.venv``) with ``src`` on PYTHONPATH. The child's exit code is
propagated, so scripts and CI can rely on 0 = all required checks passed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _fallback_python() -> str:
    """Return the best interpreter for the no-uv fallback."""

    for relative in (("bin", "python"), ("Scripts", "python.exe")):
        candidate = ROOT.joinpath(".venv", *relative)
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def build_command() -> tuple[list[str], dict[str, str], bool]:
    """Return ``(command, env, used_uv)`` for running the environment check."""

    uv = shutil.which("uv")
    env = os.environ.copy()
    if uv:
        return [uv, "run", "vidtrans", "check"], env, True
    src = str(ROOT / "src")
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join([src, existing]) if existing else src
    return [_fallback_python(), "-m", "vidtrans.cli", "check"], env, False


def main() -> int:
    """Run the check and return its exit code."""

    command, env, used_uv = build_command()
    if not used_uv:
        print(
            "uv not found; falling back to python -m vidtrans.cli check "
            "(install uv to match the documented workflow).",
            file=sys.stderr,
        )
    try:
        completed = subprocess.run(command, cwd=ROOT, env=env, check=False)
    except OSError as exc:
        print(f"failed to launch {command[0]}: {exc}", file=sys.stderr)
        return 127
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())

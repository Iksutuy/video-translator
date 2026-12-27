"""Static checks for the desktop release build helpers."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"vidtrans_scripts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_ffmpeg_targets_are_pinned_for_all_platforms() -> None:
    fetch = _load("fetch_ffmpeg")
    assert set(fetch.TARGETS) == {"linux", "win", "mac"}
    for platform, target in fetch.TARGETS.items():
        assert target.ffmpeg_url.startswith(
            "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/"
        )
        assert target.ffmpeg_url.endswith(".gz")
        assert target.ffprobe_url == (
            "https://registry.npmjs.org/ffprobe-static/-/ffprobe-static-3.1.0.tgz"
        )
        assert target.ffmpeg_license_url.endswith(".LICENSE")
        assert ("darwin" if platform == "mac" else platform) in target.ffprobe_member
    assert fetch.TARGETS["win"].exe_suffix == ".exe"
    assert fetch.TARGETS["linux"].ffprobe_member == "package/bin/linux/x64/ffprobe"
    assert fetch.TARGETS["mac"].ffprobe_member == "package/bin/darwin/arm64/ffprobe"


def test_platform_key_normalization() -> None:
    build = _load("build_desktop")
    assert build.platform_key("linux") == "linux"
    assert build.platform_key("win32") == "win"
    assert build.platform_key("darwin") == "mac"

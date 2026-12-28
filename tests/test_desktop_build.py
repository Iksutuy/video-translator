"""Static checks for the desktop release build helpers."""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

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
    from vidtrans.runtime import catalog

    assert set(fetch.TARGETS) == {"linux", "win", "mac"}
    platform_keys = {"linux": "linux-x64", "win": "win32-x64", "mac": "darwin-arm64"}
    base = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
    for platform, target in fetch.TARGETS.items():
        key = platform_keys[platform]
        release = catalog.get_release("ffmpeg", catalog.FFMPEG_VERSION)
        assert release is not None
        by_component = {asset.component: asset for asset in release.assets[key]}
        assert target.ffmpeg_url == f"{base}/ffmpeg-{key}.gz"
        assert target.ffprobe_url == f"{base}/ffprobe-{key}.gz"
        assert target.ffmpeg_asset == f"ffmpeg-{key}.gz"
        assert target.ffprobe_asset == f"ffprobe-{key}.gz"
        assert target.ffmpeg_sha256 == by_component["ffmpeg"].sha256
        assert target.ffprobe_sha256 == by_component["ffprobe"].sha256
        assert target.ffmpeg_license_url == f"{base}/{key}.LICENSE"
    assert fetch.TARGETS["win"].exe_suffix == ".exe"
    assert "ffprobe-static" not in (ROOT / "scripts" / "fetch_ffmpeg.py").read_text(
        encoding="utf-8"
    )


def test_platform_key_normalization() -> None:
    build = _load("build_desktop")
    assert build.platform_key("linux") == "linux"
    assert build.platform_key("win32") == "win"
    assert build.platform_key("darwin") == "mac"


def test_fetch_ffmpeg_extracts_gzip_pair_and_verifies_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = _load("fetch_ffmpeg")
    ffmpeg_gz = gzip.compress(b"ffmpeg-binary")
    ffprobe_gz = gzip.compress(b"ffprobe-binary")
    target = fetch.Target(
        name="linux",
        exe_suffix="",
        ffmpeg_asset="ffmpeg-linux-x64.gz",
        ffprobe_asset="ffprobe-linux-x64.gz",
        ffmpeg_url="https://example.test/ffmpeg-linux-x64.gz",
        ffprobe_url="https://example.test/ffprobe-linux-x64.gz",
        ffmpeg_sha256=hashlib.sha256(ffmpeg_gz).hexdigest(),
        ffprobe_sha256=hashlib.sha256(ffprobe_gz).hexdigest(),
        ffmpeg_license_url="https://example.test/linux-x64.LICENSE",
    )
    monkeypatch.setitem(fetch.TARGETS, "linux", target)
    payloads = {
        target.ffmpeg_url: ffmpeg_gz,
        target.ffprobe_url: ffprobe_gz,
        target.ffmpeg_license_url: b"license-text",
    }

    def fake_download(url: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payloads[url])

    monkeypatch.setattr(fetch, "download", fake_download)
    dest = tmp_path / "dest"
    work = tmp_path / "work"
    work.mkdir()

    ffmpeg_path, ffprobe_path = fetch.extract_release("linux", dest, work)

    assert ffmpeg_path == dest / "ffmpeg"
    assert ffprobe_path == dest / "ffprobe"
    assert ffmpeg_path.read_bytes() == b"ffmpeg-binary"
    assert ffprobe_path.read_bytes() == b"ffprobe-binary"
    assert (dest / "FFMPEG_LICENSE.txt").read_bytes() == b"license-text"

    bad_target = dataclasses.replace(target, ffmpeg_sha256="0" * 64)
    monkeypatch.setitem(fetch.TARGETS, "linux", bad_target)
    bad_dest = tmp_path / "bad-dest"
    with pytest.raises(RuntimeError, match="SHA-256"):
        fetch.extract_release("linux", bad_dest, work)
    assert not (bad_dest / "ffmpeg").exists()

    bad_probe = dataclasses.replace(target, ffprobe_sha256="0" * 64)
    monkeypatch.setitem(fetch.TARGETS, "linux", bad_probe)
    bad_probe_dest = tmp_path / "bad-probe-dest"
    with pytest.raises(RuntimeError, match="SHA-256"):
        fetch.extract_release("linux", bad_probe_dest, work)
    assert not (bad_probe_dest / "ffprobe").exists()

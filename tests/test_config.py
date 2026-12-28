"""Configuration tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from vidtrans.config import Settings


def test_defaults_and_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("VIDTRANS_DATA_DIR", str(tmp_path / "env-data"))
    monkeypatch.setenv("VIDTRANS_PORT", "9090")
    settings = Settings()
    assert settings.host == "127.0.0.1"
    assert settings.port == 9090
    assert settings.data_path == (tmp_path / "env-data").resolve()


def test_secret_key_auto_generated_file(tmp_path: Path) -> None:
    from cryptography.fernet import Fernet

    settings = Settings(data_dir=tmp_path / "data")
    key = settings.resolve_secret_key()
    assert key
    # The auto-generated key must be a valid Fernet key (used by SecretStore).
    Fernet(key.encode("ascii"))
    key_file = settings.data_path / "secret.key"
    assert key_file.exists()
    assert key_file.read_text(encoding="utf-8").strip() == key
    assert settings.resolve_secret_key() == key


def test_secret_key_required(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", require_secret_key=True)
    with pytest.raises(ValueError, match="SECRET_KEY"):
        settings.resolve_secret_key()


def test_non_loopback_bind_requires_auth_or_explicit_opt_in() -> None:
    with pytest.raises(ValueError, match="non-loopback"):
        Settings(host="0.0.0.0")
    allowed = Settings(host="0.0.0.0", allow_insecure_bind=True)
    assert allowed.host == "0.0.0.0"


def test_ensure_dirs(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    assert settings.work_dir.is_dir()
    assert settings.tts_cache_dir.is_dir()
    assert settings.logs_dir.is_dir()


def test_sqlalchemy_url_is_sqlite_file(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    assert settings.sqlalchemy_url.startswith("sqlite:///")


def test_ffmpeg_paths_use_runtime_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vidtrans.runtime import catalog, resolver
    from vidtrans.runtime.state import InstalledVersion, RuntimeState, save_state

    ffmpeg_name = catalog.binary_name("ffmpeg", catalog.platform_key())
    ffprobe_name = catalog.binary_name("ffprobe", catalog.platform_key())

    for name in (
        "VIDTRANS_FFMPEG",
        "VIDTRANS_FFMPEG_BIN",
        "VIDTRANS_FFPROBE",
        "VIDTRANS_FFPROBE_BIN",
        "VIDTRANS_BUNDLED_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    data_dir = tmp_path / "data"
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / ffmpeg_name).write_bytes(b"ffmpeg")
    (bundle / ffprobe_name).write_bytes(b"ffprobe")

    settings = Settings(data_dir=data_dir, secret_key="test", bundled_dir=bundle)
    assert settings.ffmpeg_path == str(bundle / ffmpeg_name)
    assert settings.ffprobe_path == str(bundle / ffprobe_name)

    managed = data_dir / "runtimes" / "ffmpeg" / "b6.1.1"
    managed.mkdir(parents=True)
    (managed / ffmpeg_name).write_bytes(b"ffmpeg")
    (managed / ffprobe_name).write_bytes(b"ffprobe")
    state = RuntimeState()
    tool = state.for_tool("ffmpeg")
    tool.active = "b6.1.1"
    tool.installed["b6.1.1"] = InstalledVersion("b6.1.1", "2026-12-28T00:00:00+00:00", 12)
    save_state(data_dir, state)
    assert settings.ffmpeg_path == str(managed / ffmpeg_name)
    assert settings.ffprobe_path == str(managed / ffprobe_name)

    explicit = Settings(data_dir=data_dir, secret_key="test", ffmpeg_bin="/custom/ffmpeg")
    assert explicit.ffmpeg_path == "/custom/ffmpeg"

    monkeypatch.setattr(resolver.shutil, "which", lambda name: f"/usr/bin/{name}")
    plain = Settings(data_dir=tmp_path / "empty", secret_key="test")
    assert plain.ffmpeg_path == f"/usr/bin/{ffmpeg_name}"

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

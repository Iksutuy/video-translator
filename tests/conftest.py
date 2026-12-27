"""Shared test fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session, sessionmaker

from vidtrans.config import Settings
from vidtrans.infra.db import engine_from_settings, make_session_factory
from vidtrans.infra.migrate import run_migrations


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    """Isolated settings with a temporary data directory and test secret key."""

    return Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
        environment="development",
    )


@pytest.fixture()
def session_factory(settings: Settings) -> sessionmaker[Session]:
    """Migrated SQLite database and session factory."""

    run_migrations(settings)
    engine = engine_from_settings(settings)
    yield make_session_factory(engine)
    engine.dispose()

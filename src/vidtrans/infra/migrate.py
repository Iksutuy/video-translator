"""Programmatic Alembic migration helper."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from vidtrans.config import Settings


def migration_config(settings: Settings) -> Config:
    """Build an Alembic config that works from a source checkout or wheel."""

    script_dir = Path(__file__).resolve().parent / "migrations"
    config = Config()
    config.set_main_option("script_location", str(script_dir))
    config.set_main_option("sqlalchemy.url", settings.sqlalchemy_url)
    return config


def run_migrations(settings: Settings) -> None:
    """Apply all database migrations."""

    settings.ensure_dirs()
    command.upgrade(migration_config(settings), "head")

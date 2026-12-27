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
    # Alembic stores options in a ConfigParser, which treats "%" as
    # interpolation syntax. SQLAlchemy percent-encodes Windows paths
    # ("C%3A%5C..."), so escape "%" for ConfigParser; get_main_option()
    # returns the original URL.
    config.set_main_option("sqlalchemy.url", settings.sqlalchemy_url.replace("%", "%%"))
    return config


def run_migrations(settings: Settings) -> None:
    """Apply all database migrations."""

    settings.ensure_dirs()
    command.upgrade(migration_config(settings), "head")

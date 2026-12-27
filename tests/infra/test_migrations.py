"""Migration smoke test."""

from __future__ import annotations

from sqlalchemy import inspect


def test_all_tables_created(settings, session_factory) -> None:
    # session_factory fixture has already run migrations.
    from vidtrans.infra.db import make_engine

    engine = make_engine(settings.sqlalchemy_url)
    tables = set(inspect(engine).get_table_names())
    assert {"tasks", "task_stages", "settings", "translation_cache", "tts_cache"} <= tables
    engine.dispose()


def test_migrations_support_percent_encoded_sqlite_paths(tmp_path) -> None:
    """Windows paths render percent-encoded; Alembic config must not interpolate them."""

    from vidtrans.config import Settings
    from vidtrans.infra.migrate import run_migrations

    settings = Settings(data_dir=tmp_path / "100% data")
    assert "%25" in settings.sqlalchemy_url
    run_migrations(settings)
    assert settings.database_path.is_file()

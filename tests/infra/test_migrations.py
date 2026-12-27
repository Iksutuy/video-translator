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

"""SQLite engine/session setup with cross-platform-safe pragmas."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from vidtrans.config import Settings


def make_engine(url: str) -> Engine:
    """Create a SQLite engine configured for concurrent API/worker access."""

    connect_args: dict[str, object] = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, future=True, connect_args=connect_args)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a session factory bound to the engine."""

    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def engine_from_settings(settings: Settings) -> Engine:
    """Create an engine from application settings."""

    settings.ensure_dirs()
    return make_engine(settings.sqlalchemy_url)


def sqlite_path_from_url(url: str) -> Path | None:
    """Extract a local SQLite file path from a SQLAlchemy URL."""

    if not url.startswith("sqlite"):
        return None
    parsed = make_url(url)
    if parsed.database and parsed.database != ":memory:":
        return Path(parsed.database)
    return None


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional session scope."""

    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

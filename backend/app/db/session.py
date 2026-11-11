"""Database engine/session wiring."""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_SQLITE_BUSY_TIMEOUT_S = 30
_SQLITE_CACHE_SIZE_KIB = 64 * 1024


@lru_cache
def get_engine():
    settings = get_settings()
    if not settings.database_url.startswith("sqlite"):
        return create_engine(settings.database_url, future=True)

    # Upload analysis writes from a background thread while requests keep
    # reading. A reader that meets the writer's lock waits (up to
    # _SQLITE_BUSY_TIMEOUT_S) instead of failing with "database is locked".
    engine = create_engine(
        settings.database_url,
        future=True,
        connect_args={"check_same_thread": False, "timeout": _SQLITE_BUSY_TIMEOUT_S},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite_connection(dbapi_connection, _connection_record):
        # With the default 2 MB page cache a large write transaction spills
        # to the file early and holds an EXCLUSIVE lock, which blocks readers
        # until it commits. A cache big enough to hold the transaction keeps
        # it at RESERVED (readers proceed) until the commit itself.
        cursor = dbapi_connection.cursor()
        cursor.execute(f"PRAGMA cache_size = -{_SQLITE_CACHE_SIZE_KIB}")
        cursor.close()

    return engine


@lru_cache
def get_session_factory():
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False, class_=Session)


def get_db_session() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()

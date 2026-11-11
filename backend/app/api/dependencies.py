"""FastAPI dependencies."""

from collections.abc import Callable, Generator

from sqlalchemy.orm import Session

from app.db.session import get_db_session, get_session_factory


def get_db() -> Generator[Session, None, None]:
    yield from get_db_session()


def get_background_session_factory() -> Callable[[], Session]:
    """Session factory for work that outlives the request (BackgroundTasks).

    A dependency rather than a direct get_session_factory() call so tests can
    point background work at the same engine they override get_db with.
    """
    return get_session_factory()

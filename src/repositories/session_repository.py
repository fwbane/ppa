"""Session repository encapsulating database calls."""

from __future__ import annotations

import builtins
from typing import Any, cast

from ..db_manager import (
    DB_PATH,
    get_all_sessions,
    get_session_by_filename,
    get_session_by_id,
    get_session_notes,
    get_session_span_by_index,
    update_session_spans,
)


class SessionRepository:
    """Repository for session-related persistence operations."""

    def __init__(self, db_path: str = DB_PATH) -> None:
        self.db_path = db_path

    def list(self) -> builtins.list[dict[str, Any]]:
        return cast(builtins.list[dict[str, Any]], get_all_sessions(self.db_path))

    def get(self, session_id: int) -> dict[str, Any] | None:
        return cast(dict[str, Any] | None, get_session_by_id(session_id, self.db_path))

    def get_by_filename(self, filename: str) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            get_session_by_filename(filename, self.db_path),
        )

    def get_span(self, session_id: int, span_index: int) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            get_session_span_by_index(session_id, span_index, self.db_path),
        )

    def update_spans(self, session_id: int, spans: list[dict[str, Any]]) -> bool:
        return cast(bool, update_session_spans(session_id, spans, self.db_path))

    def notes(
        self,
        session_id: int,
        start_time: float | None = None,
        end_time: float | None = None,
        padding: float = 0.5,
    ) -> builtins.list[dict[str, Any]]:
        return cast(
            builtins.list[dict[str, Any]],
            get_session_notes(
                session_id=session_id,
                start_time=start_time,
                end_time=end_time,
                padding=padding,
                db_path=self.db_path,
            ),
        )

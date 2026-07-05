"""Repository queries for practice sessions and note windows."""

from __future__ import annotations

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.db.models import PerformanceNote, PracticeSession


class PracticeRepository:
    """Persistence queries that back practice list and roll pagination endpoints."""

    def __init__(self, db: Session):
        self.db = db

    def get_paginated_practices(self, limit: int = 50, offset: int = 0) -> tuple[list[PracticeSession], int]:
        """Return practice sessions in reverse-chronological order with total count."""
        bounded_limit = max(1, min(limit, 500))
        bounded_offset = max(0, offset)

        items = self.db.scalars(
            select(PracticeSession)
            .order_by(PracticeSession.performed_at.desc(), PracticeSession.id.desc())
            .limit(bounded_limit)
            .offset(bounded_offset)
        ).all()
        total = int(self.db.scalar(select(func.count()).select_from(PracticeSession)) or 0)
        return items, total

    def get_notes_in_time_window(
        self,
        segment_id: str,
        start_time_ms: float,
        end_time_ms: float,
        *,
        include_end: bool = True,
    ) -> list[PerformanceNote]:
        """Return onset-ordered performance notes in a segment/time window."""
        if end_time_ms < start_time_ms:
            return []

        window_query: Select[tuple[PerformanceNote]] = (
            select(PerformanceNote)
            .where(PerformanceNote.segment_id == segment_id)
            .where(PerformanceNote.onset >= start_time_ms)
        )
        if include_end:
            window_query = window_query.where(PerformanceNote.onset <= end_time_ms)
        else:
            window_query = window_query.where(PerformanceNote.onset < end_time_ms)

        window_query = window_query.order_by(
            PerformanceNote.onset.asc(),
            PerformanceNote.pitch.asc(),
            PerformanceNote.id.asc(),
        )
        return self.db.scalars(window_query).all()


from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Base, PracticeSession, ReferenceNote, ReferencePiece, Segment


@pytest.fixture
def sqlite_engine():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_segment_fk_constraints_are_enforced(sqlite_engine):
    with Session(sqlite_engine) as session:
        session.add(
            Segment(
                practice_id="missing-practice",
                reference_id="missing-reference",
                start_time=0.0,
                end_time=100.0,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_reference_note_unique_note_index_per_reference(sqlite_engine):
    with Session(sqlite_engine) as session:
        reference = ReferencePiece(
            id="ref-1",
            title="Test Piece",
            composer="Composer",
            file_sha256="a" * 64,
            coarse_seed_signature=[60, 62, 64],
            seed_version=1,
            created_at=datetime.now(timezone.utc),
        )
        session.add(reference)
        session.commit()

        session.add_all(
            [
                ReferenceNote(
                    reference_id=reference.id,
                    note_index=0,
                    pitch=60,
                    onset=0.0,
                    duration=300.0,
                    velocity=80,
                ),
                ReferenceNote(
                    reference_id=reference.id,
                    note_index=0,
                    pitch=62,
                    onset=350.0,
                    duration=300.0,
                    velocity=82,
                ),
            ]
        )

        with pytest.raises(IntegrityError):
            session.commit()


def test_valid_segment_links_practice_and_reference(sqlite_engine):
    with Session(sqlite_engine) as session:
        practice = PracticeSession(
            id="practice-1",
            filename="practice.mid",
            duration_ms=12000.0,
        )
        reference = ReferencePiece(
            id="reference-1",
            title="Reference Piece",
            composer="Composer",
            file_sha256="b" * 64,
            coarse_seed_signature=[60, 62],
            seed_version=1,
        )
        session.add_all([practice, reference])
        session.commit()

        segment = Segment(
            id="segment-1",
            practice_id=practice.id,
            reference_id=reference.id,
            start_time=0.0,
            end_time=1000.0,
            confidence_score=0.9,
        )
        session.add(segment)
        session.commit()

        stored = session.get(Segment, "segment-1")
        assert stored is not None
        assert stored.practice_id == "practice-1"
        assert stored.reference_id == "reference-1"

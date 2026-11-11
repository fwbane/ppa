from __future__ import annotations

from datetime import datetime, timezone
from time import perf_counter

import pytest
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.orm import Session

from app.db.models import Base, PerformanceNote, PracticeSession, ReferencePiece, Segment
from app.repositories.practice_repository import PracticeRepository
from app.repositories.reference_repository import ReferenceRepository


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


def _seed_repository_fixture(session: Session) -> None:
    reference_primary = ReferencePiece(
        id="ref-1",
        title="Prelude",
        composer="Composer A",
        file_sha256="a" * 64,
        coarse_seed_signature=[60, 62, 64],
        seed_version=1,
        created_at=datetime(2026, 5, 20, 10, 0, tzinfo=timezone.utc),
    )
    reference_secondary = ReferencePiece(
        id="ref-2",
        title="Fugue",
        composer="Composer B",
        file_sha256="b" * 64,
        coarse_seed_signature=[65, 67, 69],
        seed_version=1,
        created_at=datetime(2026, 5, 21, 10, 0, tzinfo=timezone.utc),
    )
    practice_one = PracticeSession(
        id="practice-1",
        filename="practice-1.mid",
        duration_ms=12_000.0,
        performed_at=datetime(2026, 5, 21, 9, 0, tzinfo=timezone.utc),
    )
    practice_two = PracticeSession(
        id="practice-2",
        filename="practice-2.mid",
        duration_ms=15_000.0,
        performed_at=datetime(2026, 5, 22, 9, 0, tzinfo=timezone.utc),
    )
    segment_one = Segment(
        id="segment-1",
        practice_id=practice_one.id,
        reference_id=reference_primary.id,
        start_time=0.0,
        end_time=800.0,
        confidence_score=0.9,
    )
    segment_two = Segment(
        id="segment-2",
        practice_id=practice_two.id,
        reference_id=reference_primary.id,
        start_time=0.0,
        end_time=900.0,
        confidence_score=0.95,
    )
    segment_three = Segment(
        id="segment-3",
        practice_id=practice_two.id,
        reference_id=reference_secondary.id,
        start_time=100.0,
        end_time=500.0,
        confidence_score=0.82,
    )
    session.add_all(
        [
            reference_primary,
            reference_secondary,
            practice_one,
            practice_two,
            segment_one,
            segment_two,
            segment_three,
        ]
    )
    session.flush()

    # segment-1: two notes at the same onset to verify stable ordering by pitch/id.
    session.add_all(
        [
            PerformanceNote(
                id="pn-1",
                segment_id=segment_one.id,
                pitch=64,
                onset=100.0,
                duration=180.0,
                velocity=80,
                mapped_ref_note_index=0,
                cluster_id=1,
                signed_timing_error=5.0,
                pitch_mismatch_error=0.0,
                duration_error=10.0,
                dynamic_jerkiness=0.1,
                tempo_evenness=0.95,
                error_cost=0.20,
            ),
            PerformanceNote(
                id="pn-2",
                segment_id=segment_one.id,
                pitch=60,
                onset=100.0,
                duration=190.0,
                velocity=78,
                mapped_ref_note_index=0,
                cluster_id=1,
                signed_timing_error=-3.0,
                pitch_mismatch_error=1.0,
                duration_error=8.0,
                dynamic_jerkiness=0.2,
                tempo_evenness=0.90,
                error_cost=0.30,
            ),
            PerformanceNote(
                id="pn-3",
                segment_id=segment_one.id,
                pitch=67,
                onset=200.0,
                duration=175.0,
                velocity=82,
                mapped_ref_note_index=1,
                cluster_id=None,
                signed_timing_error=2.0,
                pitch_mismatch_error=0.0,
                duration_error=5.0,
                dynamic_jerkiness=0.3,
                tempo_evenness=0.85,
                error_cost=0.10,
            ),
            PerformanceNote(
                id="pn-4",
                segment_id=segment_two.id,
                pitch=61,
                onset=150.0,
                duration=180.0,
                velocity=84,
                mapped_ref_note_index=0,
                cluster_id=2,
                signed_timing_error=10.0,
                pitch_mismatch_error=2.0,
                duration_error=11.0,
                dynamic_jerkiness=0.4,
                tempo_evenness=0.80,
                error_cost=0.40,
            ),
            PerformanceNote(
                id="pn-5",
                segment_id=segment_two.id,
                pitch=69,
                onset=260.0,
                duration=170.0,
                velocity=86,
                mapped_ref_note_index=1,
                cluster_id=None,
                signed_timing_error=4.0,
                pitch_mismatch_error=0.0,
                duration_error=4.0,
                dynamic_jerkiness=0.2,
                tempo_evenness=0.88,
                error_cost=0.20,
            ),
            # For ref-2, to ensure filtering by reference_id works.
            PerformanceNote(
                id="pn-6",
                segment_id=segment_three.id,
                pitch=65,
                onset=120.0,
                duration=160.0,
                velocity=80,
                mapped_ref_note_index=0,
                cluster_id=None,
                signed_timing_error=1.0,
                pitch_mismatch_error=0.0,
                duration_error=2.0,
                dynamic_jerkiness=0.1,
                tempo_evenness=0.93,
                error_cost=0.05,
            ),
        ]
    )
    session.commit()


def test_practice_repository_pagination_orders_by_performed_at_desc(sqlite_engine):
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        repo = PracticeRepository(session)

        first_page, total = repo.get_paginated_practices(limit=1, offset=0)
        second_page, _ = repo.get_paginated_practices(limit=1, offset=1)

        assert total == 2
        assert [item.id for item in first_page] == ["practice-2"]
        assert [item.id for item in second_page] == ["practice-1"]


def test_time_window_query_inclusive_and_exclusive_boundaries(sqlite_engine):
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        repo = PracticeRepository(session)

        inclusive = repo.get_notes_in_time_window("segment-1", start_time_ms=100.0, end_time_ms=200.0)
        exclusive = repo.get_notes_in_time_window(
            "segment-1",
            start_time_ms=100.0,
            end_time_ms=200.0,
            include_end=False,
        )

        # Stable order: onset asc, then pitch asc.
        assert [note.id for note in inclusive] == ["pn-2", "pn-1", "pn-3"]
        assert [note.id for note in exclusive] == ["pn-2", "pn-1"]


def test_reference_repository_historical_averages_grouped_by_note(sqlite_engine):
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        repo = ReferenceRepository(session)

        rows = repo.get_historical_note_averages("ref-1")

        assert [row["ref_note_index"] for row in rows] == [0, 1]

        # ref index 0 has error_cost [0.2, 0.3, 0.4].
        note_zero = rows[0]
        assert note_zero["mean_error"] == pytest.approx(0.3)
        assert note_zero["stddev_error"] == pytest.approx(0.0816496581)
        assert note_zero["avg_timing_error"] == pytest.approx(4.0)
        assert note_zero["avg_togetherness"] == pytest.approx(1.0)
        assert note_zero["avg_jerkiness"] == pytest.approx((0.1 + 0.2 + 0.4) / 3)
        assert note_zero["avg_tempo_evenness"] == pytest.approx((0.95 + 0.9 + 0.8) / 3)
        assert note_zero["avg_accuracy"] == pytest.approx(0.7)

        # ref index 1 has error_cost [0.1, 0.2].
        note_one = rows[1]
        assert note_one["mean_error"] == pytest.approx(0.15)
        assert note_one["stddev_error"] == pytest.approx(0.05)

        # note_one (pn-3, pn-5) never had a matched cluster-mate in any take,
        # so it must read as "no togetherness data" (None), not a score of
        # 0.0 -- solo notes shouldn't render as if they were badly out of
        # sync (see reference_repository.get_historical_note_averages).
        assert note_one["avg_togetherness"] is None


def test_reference_repository_historical_jerkiness_is_none_when_never_measured(sqlite_engine):
    """A reference note whose jerkiness was unmeasured (None) in every take
    reports avg_jerkiness None, not 0.0 ("smooth")."""
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        for note in session.query(PerformanceNote).filter(PerformanceNote.mapped_ref_note_index == 1):
            note.dynamic_jerkiness = None
        session.commit()

        rows = ReferenceRepository(session).get_historical_note_averages("ref-1")

        assert rows[0]["avg_jerkiness"] == pytest.approx((0.1 + 0.2 + 0.4) / 3)
        assert rows[1]["avg_jerkiness"] is None


def test_reference_repository_historical_togetherness_reflects_real_cluster_offsets(sqlite_engine):
    with Session(sqlite_engine) as session:
        reference = ReferencePiece(
            id="ref-togetherness",
            title="Chords",
            composer="Composer C",
            file_sha256="c" * 64,
            coarse_seed_signature=[60, 64],
            seed_version=1,
            created_at=datetime(2026, 5, 20, 10, 0, tzinfo=timezone.utc),
        )
        practice = PracticeSession(
            id="practice-togetherness",
            filename="practice-togetherness.mid",
            duration_ms=10_000.0,
            performed_at=datetime(2026, 5, 21, 9, 0, tzinfo=timezone.utc),
        )
        segment = Segment(
            id="segment-togetherness",
            practice_id=practice.id,
            reference_id=reference.id,
            start_time=0.0,
            end_time=800.0,
            confidence_score=0.9,
        )
        session.add_all([reference, practice, segment])
        session.flush()

        # A two-note chord played 40ms apart -- genuinely out of sync, not
        # just a byproduct of being clustered in the reference score.
        session.add_all(
            [
                PerformanceNote(
                    id="pn-together-1",
                    segment_id=segment.id,
                    pitch=60,
                    onset=100.0,
                    duration=180.0,
                    velocity=80,
                    mapped_ref_note_index=0,
                    cluster_id=1,
                    error_cost=0.1,
                ),
                PerformanceNote(
                    id="pn-together-2",
                    segment_id=segment.id,
                    pitch=64,
                    onset=140.0,
                    duration=180.0,
                    velocity=80,
                    mapped_ref_note_index=1,
                    cluster_id=1,
                    error_cost=0.1,
                ),
            ]
        )
        session.commit()

        repo = ReferenceRepository(session)
        rows = repo.get_historical_note_averages("ref-togetherness")
        by_index = {row["ref_note_index"]: row for row in rows}

        # Cluster mean onset is 120.0; each note is 20ms off it, so
        # score = 1.0 - 20/25 = 0.2 for both -- a real, sub-1.0 value,
        # not the always-1.0-if-clustered value the old (buggy) binary
        # implementation produced.
        assert by_index[0]["avg_togetherness"] == pytest.approx(0.2)
        assert by_index[1]["avg_togetherness"] == pytest.approx(0.2)


def test_reference_repository_trend_timeline_grouped_by_day(sqlite_engine):
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        repo = ReferenceRepository(session)

        error_cost_timeline = repo.get_trend_timeline_data("ref-1", mode="error_cost")
        timing_timeline = repo.get_trend_timeline_data("ref-1", mode="timing")

        assert [timestamp.date().isoformat() for timestamp, _ in error_cost_timeline] == [
            "2026-05-21",
            "2026-05-22",
        ]
        assert [value for _, value in error_cost_timeline] == pytest.approx([0.2, 0.3])
        assert [value for _, value in timing_timeline] == pytest.approx([(5.0 + 3.0 + 2.0) / 3, (10.0 + 4.0) / 2])


def test_reference_repository_trend_averages_magnitude_so_errors_do_not_cancel(sqlite_engine):
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        # Reuse the fixture's first segment; replace its notes with +50/-50 ms
        # timing errors (and mirrored pitch/duration errors).
        segment = session.execute(select(Segment).where(Segment.reference_id == "ref-1")).scalars().first()
        session.execute(delete(PerformanceNote).where(PerformanceNote.segment_id == segment.id))
        session.execute(
            delete(PerformanceNote).where(
                PerformanceNote.segment_id.in_(
                    select(Segment.id).where(Segment.reference_id == "ref-1", Segment.id != segment.id)
                )
            )
        )
        for idx, sign in enumerate((1.0, -1.0)):
            session.add(
                PerformanceNote(
                    id=f"pn-cancel-{idx}",
                    segment_id=segment.id,
                    pitch=60 + idx,
                    onset=100.0 * idx,
                    duration=100.0,
                    velocity=80,
                    signed_timing_error=50.0 * sign,
                    pitch_mismatch_error=1.0 * sign,
                    duration_error=20.0 * sign,
                    error_cost=0.1,
                )
            )
        session.commit()
        repo = ReferenceRepository(session)

        assert [v for _, v in repo.get_trend_timeline_data("ref-1", mode="timing")] == pytest.approx([50.0])
        assert [v for _, v in repo.get_trend_timeline_data("ref-1", mode="pitch")] == pytest.approx([1.0])
        assert [v for _, v in repo.get_trend_timeline_data("ref-1", mode="duration")] == pytest.approx([20.0])


def test_reference_repository_rejects_invalid_trend_mode(sqlite_engine):
    with Session(sqlite_engine) as session:
        _seed_repository_fixture(session)
        repo = ReferenceRepository(session)

        with pytest.raises(ValueError):
            repo.get_trend_timeline_data("ref-1", mode="unsupported")


def test_time_window_query_large_dataset_smoke(sqlite_engine):
    with Session(sqlite_engine) as session:
        reference = ReferencePiece(
            id="ref-load",
            title="Load Piece",
            composer="Load",
            file_sha256="c" * 64,
            coarse_seed_signature=[60],
            seed_version=1,
        )
        practice = PracticeSession(
            id="practice-load",
            filename="load.mid",
            duration_ms=200_000.0,
        )
        segment = Segment(
            id="segment-load",
            practice_id=practice.id,
            reference_id=reference.id,
            start_time=0.0,
            end_time=200_000.0,
            confidence_score=1.0,
        )
        session.add_all([reference, practice, segment])
        session.flush()

        session.add_all(
            [
                PerformanceNote(
                    id=f"load-{idx}",
                    segment_id=segment.id,
                    pitch=60 + (idx % 12),
                    onset=float(idx * 10),
                    duration=100.0,
                    velocity=80,
                )
                for idx in range(10_000)
            ]
        )
        session.commit()

        repo = PracticeRepository(session)
        start = perf_counter()
        window_notes = repo.get_notes_in_time_window(
            "segment-load",
            start_time_ms=50_000.0,
            end_time_ms=60_000.0,
        )
        elapsed = perf_counter() - start

        assert len(window_notes) == 1001
        # Broad smoke target to guard against accidental O(n^2) logic.
        assert elapsed < 1.5


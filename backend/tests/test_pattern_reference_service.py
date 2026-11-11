from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.alignment.pattern_catalog import FAMILIES_BY_NAME, PatternMatch
from app.db.models import Base, ReferencePiece
from app.services.pattern_reference_service import resolve_pattern_reference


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


def _match(
    family: str = "major_scale",
    tonic_pc: int = 9,
    start_pitch: int = 33,
    octaves: int = 2,
) -> PatternMatch:
    return PatternMatch(
        family=family,
        tonic_pc=tonic_pc,
        start_pitch=start_pitch,
        octaves=octaves,
        note_indices=(),
        start_time=0.0,
        end_time=1000.0,
        confidence=0.9,
    )


def test_creates_new_row_when_none_matches(sqlite_engine):
    with Session(sqlite_engine) as session:
        match = _match()
        reference = resolve_pattern_reference(session, match)

        family = FAMILIES_BY_NAME["major_scale"]
        assert reference.pattern_family == "major_scale"
        # A freshly materialized row is built at the family's canonical
        # extent, not merely wide enough for the one match that triggered
        # creation -- see pattern_params_for's docstring.
        assert reference.pattern_params == {
            "tonic_pc": 9,
            "start_pitch": 33,
            "octaves": family.canonical_octaves,
            "repeat_apex": True,
            "tail_trim": 0,
        }
        assert reference.composer == "Exercise"
        assert reference.filename is None
        assert reference.title == "A major scale (from A1)"
        assert reference.coarse_seed_signature
        assert reference.timing_metadata is not None
        assert reference.timing_metadata["measure_starts_ms"]
        assert reference.timing_metadata["ticks_per_beat"] == 480

        notes = sorted(reference.notes, key=lambda note: note.note_index)
        assert notes[0].pitch == 33
        # tail_trim=0 for a fresh row: it closes back on the root, unlike the
        # legacy hand-authored arp files (tail_trim=1).
        assert notes[-1].pitch == 33

        total = session.scalars(select(ReferencePiece)).all()
        assert len(total) == 1


def test_reuses_existing_row_covering_extent(sqlite_engine):
    with Session(sqlite_engine) as session:
        seed_match = _match(octaves=6)
        seeded = resolve_pattern_reference(session, seed_match)

        shorter_match = _match(octaves=4)
        reused = resolve_pattern_reference(session, shorter_match)

        assert reused.id == seeded.id
        total = session.scalars(select(ReferencePiece)).all()
        assert len(total) == 1


def test_smallest_covering_row_is_chosen(sqlite_engine):
    with Session(sqlite_engine) as session:
        wide_match = _match(octaves=6)
        wide = resolve_pattern_reference(session, wide_match)

        # Force a second, narrower row to exist for the same pattern_key by
        # directly stamping one in -- resolve_pattern_reference itself would
        # never create a second row for the same key (that's exactly the
        # smallest-covering-row rule under test), so this simulates a
        # narrower row having been created first, independently.
        narrow = ReferencePiece(
            title="A major scale (from A1) [narrow]",
            composer="Exercise",
            file_sha256="b" * 64,
            coarse_seed_signature=[33, 35],
            seed_version=1,
            pattern_family="major_scale",
            pattern_params={
                "tonic_pc": 9,
                "start_pitch": 33,
                "octaves": 3,
                "repeat_apex": True,
                "tail_trim": 0,
            },
        )
        session.add(narrow)
        session.commit()

        query_match = _match(octaves=2)
        resolved = resolve_pattern_reference(session, query_match)

        assert resolved.id == narrow.id
        assert resolved.id != wide.id


def test_resolve_is_idempotent(sqlite_engine):
    with Session(sqlite_engine) as session:
        match = _match()
        first = resolve_pattern_reference(session, match)
        second = resolve_pattern_reference(session, match)

        assert first.id == second.id
        total = session.scalars(select(ReferencePiece)).all()
        assert len(total) == 1


def test_arp_family_new_row_closes_on_root_unlike_legacy_tail_trim(sqlite_engine):
    with Session(sqlite_engine) as session:
        match = _match(family="major_arp", tonic_pc=9, start_pitch=33, octaves=2)
        reference = resolve_pattern_reference(session, match)

        family = FAMILIES_BY_NAME["major_arp"]
        notes = sorted(reference.notes, key=lambda note: note.note_index)
        assert reference.pattern_params["tail_trim"] == 0
        assert reference.pattern_params["octaves"] == family.canonical_octaves
        # Legacy A_major_arp_lh (tail_trim=1) has 24 notes for octaves=4; a
        # freshly materialized row at the same extent but tail_trim=0 has one
        # more, ending back on the root instead of stopping short of it.
        assert len(notes) == 25
        assert notes[-1].pitch == 33

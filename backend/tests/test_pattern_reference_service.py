from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.alignment.pattern_catalog import FAMILIES_BY_NAME, PatternMatch
from app.db.models import Base, PracticeSession, ReferencePiece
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
    octaves: int = 6,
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
            "hands_apart": 0,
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


def test_shorter_drill_gets_a_reference_of_its_own_length(sqlite_engine):
    """Against a longer row the unplayed top octave would count as missed."""
    with Session(sqlite_engine) as session:
        usual = resolve_pattern_reference(session, _match(octaves=6))
        shorter = resolve_pattern_reference(session, _match(octaves=4))

        assert shorter.id != usual.id
        assert shorter.title == "A major scale (from A1, 4 octaves)"
        assert max(note.pitch for note in shorter.notes) == 33 + 48
        assert resolve_pattern_reference(session, _match(octaves=4)).id == shorter.id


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
        match = _match(family="major_arp", tonic_pc=9, start_pitch=33, octaves=4)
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


def test_longer_than_usual_drill_gets_its_own_row_and_keeps_pending_work(sqlite_engine):
    """A 5-octave take after a 4-octave row exists used to collide on
    file_sha256 and roll back the caller's whole transaction."""
    with Session(sqlite_engine) as session:
        usual = resolve_pattern_reference(session, _match(family="major_arp", octaves=4))
        session.add(PracticeSession(id="pending", filename="take.mid", duration_ms=1.0))
        session.flush()

        longer = resolve_pattern_reference(session, _match(family="major_arp", octaves=5))
        session.commit()

        assert longer.id != usual.id
        assert longer.pattern_params["octaves"] == 5
        assert longer.title != usual.title
        assert session.get(PracticeSession, "pending") is not None
        assert resolve_pattern_reference(session, _match(family="major_arp", octaves=5)).id == longer.id
        assert resolve_pattern_reference(session, _match(family="major_arp", octaves=4)).id == usual.id


def test_losing_the_insert_race_keeps_pending_work(sqlite_engine):
    with Session(sqlite_engine) as session:
        winner = resolve_pattern_reference(session, _match(family="major_arp", octaves=4))
        # Hide the row from the lookup, as if it were committed just after it.
        winner.pattern_params = {**winner.pattern_params, "octaves": 1}
        session.commit()
        session.add(PracticeSession(id="pending", filename="take.mid", duration_ms=1.0))
        session.flush()

        assert resolve_pattern_reference(session, _match(family="major_arp", octaves=4)).id == winner.id
        session.commit()
        assert session.get(PracticeSession, "pending") is not None


def test_hands_together_gets_its_own_row_with_both_lines(sqlite_engine):
    with Session(sqlite_engine) as session:
        single = resolve_pattern_reference(session, _match(octaves=5))
        match = replace(_match(octaves=5), hands_apart=12)
        both = resolve_pattern_reference(session, match)

        assert both.id != single.id
        assert both.title == "A major scale, hands together (from A1)"
        assert resolve_pattern_reference(session, match).id == both.id
        assert resolve_pattern_reference(session, _match(octaves=5)).id == single.id

        notes = sorted(both.notes, key=lambda note: note.note_index)
        assert len(notes) == 2 * len(single.notes)
        assert [(note.pitch, note.staff) for note in notes[:4]] == [(33, 2), (45, 1), (35, 2), (47, 1)]
        assert notes[0].onset == notes[1].onset and notes[0].cluster_id == notes[1].cluster_id


def test_rows_from_before_hands_together_still_serve_single_lines(sqlite_engine):
    with Session(sqlite_engine) as session:
        old = resolve_pattern_reference(session, _match())
        old.pattern_params = {key: value for key, value in old.pattern_params.items() if key != "hands_apart"}
        session.commit()
        assert resolve_pattern_reference(session, _match()).id == old.id
        assert resolve_pattern_reference(session, replace(_match(), hands_apart=12)).id != old.id

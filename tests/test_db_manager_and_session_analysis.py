from typing import Any, Dict, List, Tuple

import os
import sqlite3

from src import db_manager
from src.db_manager import (
    add_practice_session,
    add_reference_midi,
    get_all_references,
    get_session_by_id,
    init_db,
)
from src.note import Note
from src.session_analysis import refine_spans_with_silence, scan_performance


def make_simple_notes(count: int) -> List[Note]:
    notes: List[Note] = []
    t = 0.0
    for _ in range(count):
        notes.append(Note(pitch=60, start_time=t, end_time=t + 0.5, velocity=100))
        t += 0.5
    return notes


def test_init_db_creates_tables(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(str(db_path))

    assert db_path.exists()

    # Verify both tables exist
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (db_manager.REF_TABLE,),
        )
        assert cursor.fetchone() is not None
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (db_manager.SESSION_TABLE,),
        )
        assert cursor.fetchone() is not None
    finally:
        conn.close()


def test_add_and_get_reference_midi_monkeypatched(tmp_path, monkeypatch):
    db_path = tmp_path / "refs.db"
    init_db(str(db_path))

    # Monkeypatch load_midi_notes and create_pitch_vector so we don't need real MIDI files
    def fake_load_midi_notes(filepath: str):
        return make_simple_notes(3)

    def fake_create_pitch_vector(notes: List[Note]) -> str:
        return ",".join(str(n.pitch) for n in notes)

    monkeypatch.setattr(db_manager, "load_midi_notes", fake_load_midi_notes)
    monkeypatch.setattr(db_manager, "create_pitch_vector", fake_create_pitch_vector)

    ref_id = add_reference_midi(
        filepath="dummy.mid",
        title="Dummy",
        composer="Tester",
        performer="Robot",
        db_path=str(db_path),
    )

    assert isinstance(ref_id, int)

    refs = get_all_references(str(db_path))
    assert len(refs) == 1
    ref = refs[0]
    assert ref["title"] == "Dummy"
    assert ref["filename"] == "dummy.mid"
    assert ref["note_count"] == 3
    assert "feature_vector" in ref


def test_add_and_get_practice_session(tmp_path):
    db_path = tmp_path / "sessions.db"
    init_db(str(db_path))

    spans_data: List[Dict[str, Any]] = [
        {
            "ref_id": 1,
            "ref_title": "Dummy",
            "start_note_index": 0,
            "end_note_index": 2,
        }
    ]

    session_id = add_practice_session(
        timestamp="2025-01-01T00:00:00",
        filename="session.mid",
        duration=10.0,
        spans_analysis=spans_data,
        db_path=str(db_path),
    )

    assert isinstance(session_id, int)

    loaded = get_session_by_id(session_id, str(db_path))
    assert loaded is not None
    assert loaded["filename"] == "session.mid"
    assert isinstance(loaded["spans"], list)
    assert loaded["spans"][0]["ref_id"] == 1


def test_refine_spans_with_silence_expands_until_gap():
    # Notes every 0.1 seconds, but with a big gap in the middle
    notes = [
        Note(pitch=60, start_time=0.0, end_time=0.1, velocity=100),
        Note(pitch=60, start_time=0.1, end_time=0.2, velocity=100),
        # Gap larger than SILENCE_TIME_THRESHOLD (0.09)
        Note(pitch=60, start_time=0.5, end_time=0.6, velocity=100),
        Note(pitch=60, start_time=0.6, end_time=0.7, velocity=100),
    ]

    # Start with a span that only covers the third note; it should expand to include the fourth,
    # but not the first two due to the time gap between 0.2 and 0.5.
    spans: List[Tuple[int, int]] = [(2, 2)]

    refined = refine_spans_with_silence(spans, notes)

    assert refined == [(2, 3)]


def test_scan_performance_returns_spans_for_simple_match():
    # Create a very small "performance" and "reference" that should obviously match
    performance_notes = [
        Note(pitch=60, start_time=0.0, end_time=0.5, velocity=100),
        Note(pitch=62, start_time=0.5, end_time=1.0, velocity=100),
        Note(pitch=64, start_time=1.0, end_time=1.5, velocity=100),
    ]

    reference_library: List[Dict[str, Any]] = [
        {"id": 1, "feature_vector": "60,62,64"},
    ]

    spans_by_ref = scan_performance(performance_notes, reference_library, max_workers=1)

    assert 1 in spans_by_ref
    spans = spans_by_ref[1]
    # At least one span should cover all three notes
    assert any(start == 0 and end == 2 for start, end in spans)



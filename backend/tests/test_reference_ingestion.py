from __future__ import annotations

from pathlib import Path

import mido
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.models import Base, ReferencePiece
from app.services.reference_ingestion_service import ReferenceIngestionService
from app.services.reference_seed_builder import ReferenceSeedBuilder


def _midi_bytes(path: Path, notes: list[tuple[int, int]]) -> bytes:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    for pitch, duration_ticks in notes:
        track.append(mido.Message("note_on", note=pitch, velocity=90, time=0))
        track.append(mido.Message("note_off", note=pitch, velocity=0, time=duration_ticks))
    midi.save(path)
    return path.read_bytes()


def test_seed_builder_is_deterministic_with_chord_window():
    from app.schemas.note import NoteEvent

    builder = ReferenceSeedBuilder(seed_size=4, local_sort_window_ms=80.0)
    notes = [
        NoteEvent(note_id="n1", pitch=64, onset=0.0, duration=100.0, velocity=90),
        NoteEvent(note_id="n2", pitch=60, onset=30.0, duration=100.0, velocity=90),
        NoteEvent(note_id="n3", pitch=67, onset=500.0, duration=100.0, velocity=90),
        NoteEvent(note_id="n4", pitch=72, onset=1000.0, duration=100.0, velocity=90),
    ]
    assert builder.build_seed_signature(notes) == [60, 64, 67, 72]


def test_reference_ingestion_duplicate_is_idempotent(tmp_path):
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    midi_content = _midi_bytes(tmp_path / "ref.mid", [(60, 480), (62, 480), (64, 480)])

    with Session(engine) as session:
        service = ReferenceIngestionService(session)
        first = service.ingest_reference_file("ref.mid", midi_content)
        second = service.ingest_reference_file("ref.mid", midi_content)

        assert first.status == "ingested"
        assert second.status == "duplicate"
        assert second.reference_id == first.reference_id
        persisted = session.query(ReferencePiece).all()
        assert len(persisted) == 1
        assert persisted[0].coarse_seed_signature[:3] == [60, 62, 64]
        assert persisted[0].timing_metadata is not None
        assert persisted[0].timing_metadata["ticks_per_beat"] == 480
        assert persisted[0].timing_metadata["tempo_changes"][0]["tick"] == 0

    Base.metadata.drop_all(engine)
    engine.dispose()

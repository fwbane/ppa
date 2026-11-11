from __future__ import annotations

import importlib.util
from pathlib import Path

import mido
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, PerformanceNote, PracticeSession, ReferenceNote, ReferencePiece, Segment

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "realign_all_segments.py"
_spec = importlib.util.spec_from_file_location("realign_all_segments", _SCRIPT)
realign = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(realign)

PITCHES = [60, 62, 64, 65, 67, 69, 71, 72]


def _write_midi(path: Path) -> None:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    for pitch in PITCHES:
        track.append(mido.Message("note_on", note=pitch, velocity=90, time=0))
        track.append(mido.Message("note_off", note=pitch, velocity=0, time=240))
    midi.save(path)


def _setup(tmp_path):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", future=True, poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, class_=Session)
    midi_path = tmp_path / "p.mid"
    _write_midi(midi_path)
    with factory() as db:
        ref = ReferencePiece(title="scale", composer="x", filename="scale.mid", file_sha256="0" * 64)
        db.add(ref)
        db.flush()
        for i, pitch in enumerate(PITCHES):
            db.add(
                ReferenceNote(
                    reference_id=ref.id, note_index=i, pitch=pitch, onset=i * 500.0, duration=250.0, velocity=90
                )
            )
        good = PracticeSession(filename="good.mid", duration_ms=4000.0, audio_url=str(midi_path))
        missing = PracticeSession(filename="missing.mid", duration_ms=4000.0, audio_url=str(tmp_path / "nope.mid"))
        db.add_all([good, missing])
        db.flush()
        for practice in (good, missing):
            db.add(Segment(practice_id=practice.id, reference_id=ref.id, start_time=0.0, end_time=4000.0, confidence_score=0.9))
        db.flush()
        db.add(PerformanceNote(
            segment_id=db.scalars(select(Segment).where(Segment.practice_id == missing.id)).one().id,
            pitch=1, onset=1.0, duration=1.0, velocity=1,
        ))
        db.commit()
        ids = (good.id, missing.id)
    return factory, ids


def test_realign_processes_good_practice_and_skips_missing_file(tmp_path):
    factory, (good_id, missing_id) = _setup(tmp_path)

    counts = realign.main([], session_factory=factory)

    assert counts == {"practices": 1, "skipped": 1, "segments": 1, "references": 1}
    with factory() as db:
        good_seg = db.scalars(select(Segment).where(Segment.practice_id == good_id)).one()
        notes = db.scalars(select(PerformanceNote).where(PerformanceNote.segment_id == good_seg.id)).all()
        assert len(notes) == len(PITCHES)
        assert good_seg.aggregate_stats is not None
        assert db.get(PracticeSession, good_id).aggregate_stats is not None
        # Missing-file practice untouched: its sentinel note remains, no stats written.
        missing_seg = db.scalars(select(Segment).where(Segment.practice_id == missing_id)).one()
        sentinel = db.scalars(select(PerformanceNote).where(PerformanceNote.segment_id == missing_seg.id)).all()
        assert [n.pitch for n in sentinel] == [1]
        assert db.get(PracticeSession, missing_id).aggregate_stats is None


def test_realign_dry_run_writes_nothing(tmp_path):
    factory, (good_id, _) = _setup(tmp_path)

    counts = realign.main(["--dry-run"], session_factory=factory)

    assert counts["practices"] == 1
    with factory() as db:
        assert db.scalars(select(PerformanceNote).join(Segment).where(Segment.practice_id == good_id)).all() == []
        assert db.get(PracticeSession, good_id).aggregate_stats is None

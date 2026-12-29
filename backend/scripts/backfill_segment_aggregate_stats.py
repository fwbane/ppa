#!/usr/bin/env python3
"""Recompute Segment.aggregate_stats for every segment.

New/edited segments compute and persist this themselves (see practices.py's
_recompute_and_persist_performance_notes). Run this script whenever the
AggregateStats shape changes (new fields) so pre-existing rows aren't stuck
with stale/missing data, or once for a pre-existing database that predates
this column entirely.

Run as `python scripts/backfill_segment_aggregate_stats.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PerformanceNote, ReferenceNote, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.performance_analyzer import TAKE_LEVEL_FIELDS, PerformanceAnalyzer  # noqa: E402


def _to_note_event(row) -> NoteEvent:
    return NoteEvent(note_id=row.id, pitch=row.pitch, onset=row.onset, duration=row.duration, velocity=row.velocity)


def _performance_row_to_aligned(row: PerformanceNote):
    from app.schemas.note import AlignedNote

    return AlignedNote(
        note_id=row.id,
        pitch=row.pitch,
        onset=row.onset,
        duration=row.duration,
        velocity=row.velocity,
        ref_note_index=row.mapped_ref_note_index,
        ornament_ref_note_index=row.ornament_ref_note_index,
        expected_start_time=row.expected_start_time,
        segment_id=row.segment_id,
        cluster_id=row.cluster_id,
        signed_timing_error=row.signed_timing_error,
        pitch_mismatch_error=row.pitch_mismatch_error,
        duration_error=row.duration_error,
        dynamic_jerkiness=row.dynamic_jerkiness,
        tempo_evenness=row.tempo_evenness,
        tempo_ratio_delta=row.tempo_ratio_delta,
        velocity_deviation=row.velocity_deviation,
        chord_offset=row.chord_offset,
        error_cost=row.error_cost,
    )


def main() -> None:
    analyzer = PerformanceAnalyzer()
    session = get_session_factory()()
    try:
        segments = session.scalars(select(Segment)).all()
        print(f"Recomputing {len(segments)} segment(s)...")
        for segment in segments:
            performance_rows = session.scalars(
                select(PerformanceNote).where(PerformanceNote.segment_id == segment.id)
            ).all()
            reference_rows = session.scalars(
                select(ReferenceNote).where(ReferenceNote.reference_id == segment.reference_id)
            ).all()
            aligned_notes = [_performance_row_to_aligned(row) for row in performance_rows]
            reference_notes = [_to_note_event(row) for row in reference_rows]
            earlier = segment.aggregate_stats or {}
            segment.aggregate_stats = analyzer.aggregate_performance_stats(
                aligned_notes,
                reference_notes=reference_notes,
            ).model_dump() | {key: earlier[key] for key in TAKE_LEVEL_FIELDS if key in earlier}
        session.commit()
        print("Done.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

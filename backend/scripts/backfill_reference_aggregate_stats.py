#!/usr/bin/env python3
"""Recompute ReferencePiece.aggregate_stats for every reference.

New/edited segments compute and persist this themselves (see practices.py's
_recompute_reference_aggregate_stats). Run this script whenever the
AggregateStats shape changes (new fields) so pre-existing rows aren't stuck
with stale/missing data, or once for a pre-existing database that predates
this column entirely.

Run as `python scripts/backfill_reference_aggregate_stats.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PerformanceNote, ReferencePiece, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.schemas.note import AlignedNote  # noqa: E402
from app.services.performance_analyzer import PerformanceAnalyzer  # noqa: E402


def _performance_row_to_aligned(row: PerformanceNote) -> AlignedNote:
    return AlignedNote(
        note_id=row.id,
        pitch=row.pitch,
        onset=row.onset,
        duration=row.duration,
        velocity=row.velocity,
        ref_note_index=row.mapped_ref_note_index,
        expected_start_time=row.expected_start_time,
        segment_id=row.segment_id,
        cluster_id=row.cluster_id,
        signed_timing_error=row.signed_timing_error,
        pitch_mismatch_error=row.pitch_mismatch_error,
        duration_error=row.duration_error,
        dynamic_jerkiness=row.dynamic_jerkiness,
        tempo_evenness=row.tempo_evenness,
        error_cost=row.error_cost,
    )


def main() -> None:
    analyzer = PerformanceAnalyzer()
    session = get_session_factory()()
    try:
        references = session.scalars(select(ReferencePiece)).all()
        print(f"Recomputing {len(references)} reference(s)...")
        for reference in references:
            rows = session.scalars(
                select(PerformanceNote)
                .join(Segment, Segment.id == PerformanceNote.segment_id)
                .where(Segment.reference_id == reference.id)
            ).all()
            if not rows:
                continue
            aligned_notes = [_performance_row_to_aligned(row) for row in rows]
            reference.aggregate_stats = analyzer.aggregate_performance_stats(aligned_notes).model_dump()
        session.commit()
        print("Done.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

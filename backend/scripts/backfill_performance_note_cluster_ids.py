#!/usr/bin/env python3
"""Recompute PerformanceNote.cluster_id for every performance note.

cluster_id is assigned once at segment-write time (see practices.py's
_recompute_and_persist_performance_notes -> PerformanceAnalyzer.
calculate_note_metrics -> build_reference_clusters) and persisted as-is
after that. Run this script whenever build_reference_clusters' chord-
detection window changes, so pre-existing rows aren't stuck with stale
cluster assignments -- e.g. the chord_cluster_window_ms fix that stopped
fast monophonic ornaments (trills, turns, grace-note runs) from being
misclassified as chords.

This only touches PerformanceNote.cluster_id. Run
backfill_segment_aggregate_stats.py, backfill_practice_aggregate_stats.py,
backfill_reference_aggregate_stats.py, and backfill_reference_note_averages.py
afterward, in that order, since they all read the persisted cluster_id
column rather than recomputing it themselves.

Run as `python scripts/backfill_performance_note_cluster_ids.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PerformanceNote, ReferenceNote, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.metrics import build_reference_clusters  # noqa: E402


def _to_note_event(row: ReferenceNote) -> NoteEvent:
    return NoteEvent(note_id=row.id, pitch=row.pitch, onset=row.onset, duration=row.duration, velocity=row.velocity)


def main() -> None:
    session = get_session_factory()()
    try:
        segments = session.scalars(select(Segment)).all()
        print(f"Recomputing cluster_id for performance notes in {len(segments)} segment(s)...")
        for segment in segments:
            reference_rows = session.scalars(
                select(ReferenceNote)
                .where(ReferenceNote.reference_id == segment.reference_id)
                .order_by(ReferenceNote.note_index)
            ).all()
            if not reference_rows:
                continue
            reference_events = [_to_note_event(row) for row in reference_rows]
            cluster_by_ref_index = build_reference_clusters(reference_events)

            performance_rows = session.scalars(
                select(PerformanceNote).where(PerformanceNote.segment_id == segment.id)
            ).all()
            for row in performance_rows:
                row.cluster_id = (
                    cluster_by_ref_index.get(row.mapped_ref_note_index)
                    if row.mapped_ref_note_index is not None
                    else None
                )
        session.commit()
        print("Done.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

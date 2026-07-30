#!/usr/bin/env python3
"""Backfill PerformanceNote.tempo_ratio_delta for rows persisted before the
field existed (see compute_tempo_ratio_delta / PerformanceAnalyzer).

Unlike the pitch-mismatch backfill, this isn't a simple per-row resign --
tempo_ratio_delta depends on the local tempo ratio sequence across a whole
segment's aligned notes, so it's recomputed per segment from the same
mapped_ref_note_index alignment that's already persisted (the alignment
itself is not recomputed, only the ratio/delta derived from it).

Reproduces PerformanceAnalyzer.calculate_note_metrics' ordering
(_normalize_alignment_map sorts by (reference onset, practice onset, practice
pitch)) closely enough for this derived, direction-only coloring signal --
exact reproduction isn't required since alignment pairs are unchanged.

Run as `python scripts/backfill_tempo_ratio_delta.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PerformanceNote, ReferenceNote, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.metrics import (  # noqa: E402
    compute_tempo_ratio_delta,
    compute_tempo_ratios_for_pairs,
)

TIMING_LOOKBACK_NOTES = 10  # PerformanceAnalyzer's default -- keep in sync.


def main() -> None:
    session = get_session_factory()()
    try:
        segments = session.scalars(select(Segment)).all()
        print(f"Recomputing tempo_ratio_delta across {len(segments)} segment(s)...")

        updated = 0
        for segment in segments:
            performance_rows = session.scalars(
                select(PerformanceNote).where(
                    PerformanceNote.segment_id == segment.id,
                    PerformanceNote.mapped_ref_note_index.is_not(None),
                )
            ).all()
            if not performance_rows:
                continue

            reference_rows = session.scalars(
                select(ReferenceNote)
                .where(ReferenceNote.reference_id == segment.reference_id)
                .order_by(ReferenceNote.note_index.asc())
            ).all()
            if not reference_rows:
                continue

            sorted_rows = sorted(
                performance_rows,
                key=lambda row: (
                    reference_rows[row.mapped_ref_note_index].onset,
                    row.onset,
                    row.pitch,
                ),
            )
            ordered_alignment_pairs = [(i, row.mapped_ref_note_index) for i, row in enumerate(sorted_rows)]

            ratios = compute_tempo_ratios_for_pairs(
                ordered_alignment_pairs=ordered_alignment_pairs,
                practice_notes=sorted_rows,
                reference_notes=reference_rows,
                lookback_notes=TIMING_LOOKBACK_NOTES,
            )
            deltas = compute_tempo_ratio_delta(ratios=ratios)

            for row, delta in zip(sorted_rows, deltas):
                row.tempo_ratio_delta = round(delta, 6)
                updated += 1

        session.commit()
        print(f"Updated {updated} note(s) across {len(segments)} segment(s).")
    finally:
        session.close()


if __name__ == "__main__":
    main()

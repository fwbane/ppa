#!/usr/bin/env python3
"""Recompute PerformanceNote.pitch_mismatch_error as signed (practice pitch
minus reference pitch) instead of the old unsigned abs() value.

The old stored value was abs()'d, which is not invertible -- there's no way
to recover the original sign from it. But the alignment itself (which
performance note maps to which reference note, via mapped_ref_note_index)
hasn't changed, so this is a cheap direct recompute of one field per
already-aligned note, not a full realignment. error_cost is unaffected
(compute_error_cost already re-abs()es pitch_mismatch_error internally), so
it's left as-is.

Run once after deploying the signed-pitch change (see
PerformanceAnalyzer.calculate_note_metrics), then re-run
backfill_segment/practice/reference_aggregate_stats.py so their cached
pitch_error_stats bundles reflect the corrected sign too.

Run as `python scripts/backfill_signed_pitch_mismatch.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PerformanceNote, ReferenceNote, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402


def main() -> None:
    session = get_session_factory()()
    try:
        rows = session.scalars(
            select(PerformanceNote).where(PerformanceNote.mapped_ref_note_index.is_not(None))
        ).all()
        print(f"Recomputing pitch_mismatch_error sign for {len(rows)} note(s)...")

        # Cache reference-note pitch lookups per (reference_id, note_index) --
        # many performance notes share the same segment/reference.
        ref_pitch_cache: dict[tuple[str, int], int] = {}
        segment_reference_cache: dict[str, str] = {}
        updated = 0

        for row in rows:
            reference_id = segment_reference_cache.get(row.segment_id)
            if reference_id is None:
                segment = session.get(Segment, row.segment_id)
                if segment is None:
                    continue
                reference_id = segment.reference_id
                segment_reference_cache[row.segment_id] = reference_id

            cache_key = (reference_id, row.mapped_ref_note_index)
            ref_pitch = ref_pitch_cache.get(cache_key)
            if ref_pitch is None:
                ref_note = session.scalars(
                    select(ReferenceNote).where(
                        ReferenceNote.reference_id == reference_id,
                        ReferenceNote.note_index == row.mapped_ref_note_index,
                    )
                ).first()
                if ref_note is None:
                    continue
                ref_pitch = ref_note.pitch
                ref_pitch_cache[cache_key] = ref_pitch

            row.pitch_mismatch_error = float(row.pitch - ref_pitch)
            updated += 1

        session.commit()
        print(f"Updated {updated} of {len(rows)} note(s).")
    finally:
        session.close()


if __name__ == "__main__":
    main()

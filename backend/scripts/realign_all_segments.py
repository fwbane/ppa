#!/usr/bin/env python3
"""Re-run note alignment and metrics for every existing segment.

Use after the alignment/metric logic changes so persisted PerformanceNote rows
and aggregate stats match the current code. For each practice: its MIDI is
re-read (practices whose file is missing or unreadable are skipped and left
unchanged), each segment's PerformanceNote rows are deleted and recomputed,
then the practice stats are rolled up and committed (one commit per practice).
Finally each touched reference's stats and note averages are recomputed once.

Options:
  --dry-run          do the work, report counts, then roll back (writes nothing)
  --practice-id ID   only process this practice

Run as `python scripts/realign_all_segments.py [--dry-run] [--practice-id ID]`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select  # noqa: E402

from app.db.models import PerformanceNote, PracticeSession, ReferencePiece, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.schemas.note import SegmentBoundary  # noqa: E402
from app.services.practice_ingestion_service import (  # noqa: E402
    read_practice_notes,
    recompute_and_persist_performance_notes,
    recompute_practice_aggregate_stats,
    recompute_reference_aggregate_stats,
    recompute_reference_note_averages,
    reference_notes_for_id,
)


def main(argv: list[str] | None = None, session_factory=None) -> dict[str, int]:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="report counts, write nothing")
    parser.add_argument("--practice-id", help="only process this practice")
    args = parser.parse_args(argv)

    session = (session_factory or get_session_factory())()
    counts = {"practices": 0, "skipped": 0, "segments": 0, "references": 0}
    touched_reference_ids: set[str] = set()
    try:
        query = select(PracticeSession).order_by(PracticeSession.performed_at.asc(), PracticeSession.id.asc())
        if args.practice_id:
            query = query.where(PracticeSession.id == args.practice_id)
        practices = session.scalars(query).all()
        if args.practice_id:
            print(
                "WARNING: --practice-id given; reference rollups will mix legacy and "
                "realigned segments until a full run."
            )
        print(f"{'[dry-run] ' if args.dry_run else ''}Realigning {len(practices)} practice(s)...")

        references: dict[str, ReferencePiece] = {}
        for practice in practices:
            notes = read_practice_notes(practice)
            if not notes:
                print(f"skip (no readable notes): {practice.filename}")
                counts["skipped"] += 1
                continue
            segments = session.scalars(
                select(Segment).where(Segment.practice_id == practice.id).order_by(Segment.start_time.asc())
            ).all()
            try:
                for segment in segments:
                    reference = references.get(segment.reference_id) or session.get(
                        ReferencePiece, segment.reference_id
                    )
                    references[segment.reference_id] = reference
                    session.execute(delete(PerformanceNote).where(PerformanceNote.segment_id == segment.id))
                    session.flush()
                    recompute_and_persist_performance_notes(
                        db=session,
                        segment=segment,
                        practice_notes=notes,
                        boundary=SegmentBoundary(
                            reference_id=segment.reference_id,
                            start_time=segment.start_time,
                            end_time=segment.end_time,
                            confidence_score=segment.confidence_score or 0.0,
                        ),
                        reference_notes=reference_notes_for_id(session, segment.reference_id),
                        reference_title=reference.title if reference else None,
                        reference_timing_metadata=reference.timing_metadata if reference else None,
                        reference_pattern_family=reference.pattern_family if reference else None,
                    )
                    touched_reference_ids.add(segment.reference_id)
                # Practice stats pool per-segment stats, so only after every segment.
                recompute_practice_aggregate_stats(db=session, practice=practice)
                if args.dry_run:
                    session.rollback()
                else:
                    session.commit()
            except Exception:
                session.rollback()
                raise
            counts["practices"] += 1
            counts["segments"] += len(segments)
            print(f"{'would realign' if args.dry_run else 'realigned'}: {practice.filename} ({len(segments)} segment(s))")

        counts["references"] = len(touched_reference_ids)
        if not args.dry_run:
            for reference_id in sorted(touched_reference_ids):
                recompute_reference_aggregate_stats(db=session, reference_id=reference_id)
                recompute_reference_note_averages(db=session, reference_id=reference_id)
            session.commit()
        print(
            f"{'[dry-run] ' if args.dry_run else ''}Done: {counts['practices']} practice(s), "
            f"{counts['segments']} segment(s), {counts['references']} reference(s), "
            f"{counts['skipped']} skipped."
        )
    finally:
        session.rollback()
        session.close()
    return counts


if __name__ == "__main__":
    main()

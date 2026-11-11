#!/usr/bin/env python3
"""Drop duplicate segment recognitions for every existing practice.

New uploads consolidate overlapping recognitions themselves (see
practice_ingestion_service's consolidate_overlapping_recognitions), but that only runs at
upload time. Run this once against a pre-existing database to clean up
practices that were analyzed before that consolidation step existed -- e.g.
a played passage that matched two references whose notes mostly overlap
(a piece's right- and left-hand arpeggio references, say), keeping whichever
segment has the highest confidence and/or lowest alignment cost.

Run as `python scripts/consolidate_overlapping_recognitions.py [--dry-run]`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.services.practice_ingestion_service import (  # noqa: E402
    consolidate_overlapping_recognitions,
    recompute_practice_aggregate_stats,
    recompute_reference_aggregate_stats,
    recompute_reference_note_averages,
)
from app.db.models import PracticeSession, Segment  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be dropped without committing any changes.",
    )
    args = parser.parse_args()

    session = get_session_factory()()
    try:
        practices = session.scalars(select(PracticeSession)).all()
        print(f"Checking {len(practices)} practice(s) for overlapping recognitions...")
        total_dropped = 0
        for practice in practices:
            reference_ids_before = set(
                session.scalars(select(Segment.reference_id).where(Segment.practice_id == practice.id)).all()
            )
            dropped = consolidate_overlapping_recognitions(db=session, practice=practice)
            if not dropped:
                continue
            total_dropped += dropped
            print(f"  practice {practice.id} ({practice.filename}): dropped {dropped} duplicate segment(s)")
            recompute_practice_aggregate_stats(db=session, practice=practice)
            for reference_id in reference_ids_before:
                recompute_reference_aggregate_stats(db=session, reference_id=reference_id)
                recompute_reference_note_averages(db=session, reference_id=reference_id)

        if args.dry_run:
            session.rollback()
            print(f"Dry run: would drop {total_dropped} duplicate segment(s) total. No changes committed.")
        else:
            session.commit()
            print(f"Done. Dropped {total_dropped} duplicate segment(s) total across {len(practices)} practice(s).")
    finally:
        session.close()


if __name__ == "__main__":
    main()

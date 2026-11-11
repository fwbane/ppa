#!/usr/bin/env python3
"""Recompute PracticeSession.aggregate_stats for every practice.

New/edited segments compute and persist this themselves (see
practice_ingestion_service.recompute_practice_aggregate_stats). Run this script
whenever the AggregateStats shape changes (new fields) so pre-existing rows
aren't stuck with stale/missing data, or once for a pre-existing database that
predates this column entirely.

Pooled accuracy/coverage come from each segment's stored stats, so run
`backfill_segment_aggregate_stats.py` (or `realign_all_segments.py`) first.

Run as `python scripts/backfill_practice_aggregate_stats.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PracticeSession  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.practice_ingestion_service import recompute_practice_aggregate_stats  # noqa: E402


def main() -> None:
    session = get_session_factory()()
    try:
        items = session.scalars(select(PracticeSession)).all()
        print(f"Recomputing {len(items)} practice(s)...")
        for practice in items:
            recompute_practice_aggregate_stats(db=session, practice=practice)
        session.commit()
        print("Done.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

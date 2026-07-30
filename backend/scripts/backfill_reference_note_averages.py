#!/usr/bin/env python3
"""Recompute ReferencePiece.note_averages for every reference.

New/edited segments compute and persist this themselves (see practices.py's
_recompute_reference_note_averages). Run this script once against a
pre-existing database whenever get_historical_note_averages's aggregation
logic changes, so pre-existing rows aren't stuck with stale data -- e.g. the
avg_togetherness fix that replaced a binary reference-cluster-membership flag
with a real cross-performance onset-compactness score.

Run as `python scripts/backfill_reference_note_averages.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.repositories.reference_repository import ReferenceRepository  # noqa: E402


def main() -> None:
    session = get_session_factory()()
    try:
        repo = ReferenceRepository(session)
        references = session.scalars(select(ReferencePiece)).all()
        print(f"Recomputing note averages for {len(references)} reference(s)...")
        for reference in references:
            reference.note_averages = repo.get_historical_note_averages(reference.id)
        session.commit()
        print("Done.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

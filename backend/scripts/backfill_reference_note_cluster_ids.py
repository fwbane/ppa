#!/usr/bin/env python3
"""Recompute ReferenceNote.cluster_id for every reference note.

cluster_id is assigned once at ingestion time (see
ReferenceIngestionService.ingest_reference_file) and persisted as-is after
that -- GET /references/{id} just reads it back (see references.py's
_reference_notes_to_aligned_notes) rather than recomputing it per request.
Run this script whenever build_reference_clusters' chord-detection window
changes, so pre-existing rows aren't stuck with stale cluster assignments,
or once for a pre-existing database that predates this column being
populated at all.

Run as `python scripts/backfill_reference_note_cluster_ids.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import ReferenceNote, ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.metrics import build_reference_clusters  # noqa: E402


def _to_note_event(row: ReferenceNote) -> NoteEvent:
    return NoteEvent(note_id=row.id, pitch=row.pitch, onset=row.onset, duration=row.duration, velocity=row.velocity)


def main() -> None:
    session = get_session_factory()()
    try:
        references = session.scalars(select(ReferencePiece)).all()
        print(f"Recomputing cluster_id for {len(references)} reference(s)...")
        for reference in references:
            rows = session.scalars(
                select(ReferenceNote)
                .where(ReferenceNote.reference_id == reference.id)
                .order_by(ReferenceNote.note_index)
            ).all()
            if not rows:
                continue
            events = [_to_note_event(row) for row in rows]
            cluster_by_index = build_reference_clusters(events)
            for index, row in enumerate(rows):
                row.cluster_id = cluster_by_index.get(index)
        session.commit()
        print("Done.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Ingest every MIDI file in a directory as a practice session.

Reuses the same segmentation/alignment/aggregate-stats logic as the
POST /practices/upload endpoint (imported from app.api.routes.practices),
just reading files already on disk instead of an HTTP upload. Existing
PracticeSession rows are matched by filename, so rerunning the script
skips files already ingested.

Run as `python scripts/ingest_practices_from_directory.py [directory]`
(defaults to data/performance at the repo root).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.alignment.base import ReferencePiece as AlignerReferencePiece  # noqa: E402
from app.api.routes.practices import (  # noqa: E402
    _infer_performed_at,
    _persist_segment_with_metrics,
    _recompute_practice_aggregate_stats,
    _recompute_reference_aggregate_stats,
    _reference_notes_for_id,
    _to_reference_events,
)
from app.db.models import PracticeSession, ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.midi_processor import MidiProcessingError, MidiProcessor  # noqa: E402
from app.services.segmentation_service import SegmentationService  # noqa: E402

DEFAULT_DIRECTORY = Path(__file__).resolve().parents[2] / "data" / "performance"
MIDI_SUFFIXES = {".mid", ".midi"}


def _file_created_at(path: Path) -> float:
    """Earliest OS-reported timestamp for a file.

    Linux has no reliable birth time via os.stat, so this falls back to
    st_ctime (inode metadata change time) -- still a better guess than
    st_mtime for files that were just copied into place, since copying
    across filesystems (as with a fresh `cp` into data/performance) can
    reset mtime to the copy time.
    """
    stat = path.stat()
    return getattr(stat, "st_birthtime", stat.st_ctime)


def main() -> None:
    directory = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_DIRECTORY
    midi_paths = sorted(p for p in directory.iterdir() if p.suffix.lower() in MIDI_SUFFIXES)
    print(f"Found {len(midi_paths)} MIDI file(s) in {directory}")

    segmentation_service = SegmentationService()
    session = get_session_factory()()
    try:
        existing_filenames = set(session.scalars(select(PracticeSession.filename)).all())
        references = session.scalars(select(ReferencePiece).order_by(ReferencePiece.created_at.asc())).all()
        aligner_library = [
            AlignerReferencePiece(
                reference_id=reference.id,
                notes=_to_reference_events(reference.notes),
                title=reference.title,
                timing_metadata=reference.timing_metadata,
            )
            for reference in references
            if reference.notes
        ]
        reference_by_id = {reference.id: reference for reference in references}

        ingested = skipped = failed = 0
        for path in midi_paths:
            if path.name in existing_filenames:
                print(f"skip (already ingested): {path.name}")
                skipped += 1
                continue

            try:
                notes, metadata = MidiProcessor(str(path)).extract_notes_with_metadata()
            except MidiProcessingError as exc:
                print(f"failed ({exc.message}): {path.name}")
                failed += 1
                continue

            practice = PracticeSession(
                filename=path.name,
                duration_ms=metadata.total_duration_ms,
                audio_url=str(path),
                performed_at=_infer_performed_at(path.name, None, file_created_at=_file_created_at(path)),
            )
            session.add(practice)
            session.flush()

            boundaries = segmentation_service.detect_segments(notes, aligner_library)
            seen_boundaries: set[tuple[str, float, float]] = set()
            touched_reference_ids: set[str] = set()
            for boundary in boundaries:
                boundary_key = (boundary.reference_id, round(boundary.start_time, 3), round(boundary.end_time, 3))
                if boundary_key in seen_boundaries:
                    continue
                seen_boundaries.add(boundary_key)
                touched_reference_ids.add(boundary.reference_id)
                reference = reference_by_id.get(boundary.reference_id)
                _persist_segment_with_metrics(
                    db=session,
                    practice=practice,
                    practice_notes=notes,
                    boundary=boundary,
                    reference_notes=_reference_notes_for_id(session, boundary.reference_id),
                    reference_title=reference.title if reference else None,
                    reference_timing_metadata=reference.timing_metadata if reference else None,
                )

            _recompute_practice_aggregate_stats(db=session, practice=practice)
            for reference_id in touched_reference_ids:
                _recompute_reference_aggregate_stats(db=session, reference_id=reference_id)
            session.commit()
            print(f"ingested: {path.name} ({len(notes)} notes, {len(boundaries)} segment(s))")
            existing_filenames.add(path.name)
            ingested += 1

        print(f"Done. ingested={ingested} skipped={skipped} failed={failed}")
    finally:
        session.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Benchmark SegmentationService.detect_segments on MIDI files (read-only).

Loads the reference library from the database the same way
scripts/ingest_practices_from_directory.py does, but never writes to it.

Run from backend/: `uv run python scripts/bench_segment_detection.py FILE.mid [...]`
"""

from __future__ import annotations

import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.alignment.base import ReferencePiece as AlignerReferencePiece  # noqa: E402
from app.services.practice_ingestion_service import to_reference_events  # noqa: E402
from app.db.models import ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.midi_processor import MidiProcessor  # noqa: E402
from app.services.segmentation_service import SegmentationService  # noqa: E402


def _peak_rss_mb() -> float:
    # Linux reports ru_maxrss in KB (macOS reports bytes).
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 1024 if sys.platform.startswith("linux") else peak / (1024 * 1024)


def main() -> None:
    if len(sys.argv) < 2:
        print(f"usage: {sys.argv[0]} FILE.mid [FILE.mid ...]", file=sys.stderr)
        sys.exit(2)

    session = get_session_factory()()
    try:
        references = session.scalars(select(ReferencePiece).order_by(ReferencePiece.created_at.asc())).all()
        library = [
            AlignerReferencePiece(
                reference_id=reference.id,
                notes=to_reference_events(reference.notes),
                title=reference.title,
                timing_metadata=reference.timing_metadata,
                pattern_family=reference.pattern_family,
            )
            for reference in references
            if reference.notes
        ]
        session.rollback()
    finally:
        session.close()
    print(f"Loaded {len(library)} reference(s); RSS after load: {_peak_rss_mb():.0f} MB")

    service = SegmentationService()
    for arg in sys.argv[1:]:
        path = Path(arg)
        notes, _metadata = MidiProcessor(str(path)).extract_notes_with_metadata()
        start = time.perf_counter()
        boundaries = service.detect_segments(notes, library)
        wall = time.perf_counter() - start
        print(
            f"{path.name}: wall={wall:.2f}s peak_rss={_peak_rss_mb():.0f}MB "
            f"notes={len(notes)} boundaries={len(boundaries)}"
        )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Backfill measure_starts_ms for references whose source MIDI has no time_signature event.

The scale/arpeggio drill MIDI files were generated programmatically (see
scale_builder.py) without a time_signature meta message, so
MidiProcessor._build_measure_starts_ms unconditionally left measure_starts_ms
empty for them at ingestion time (see midi_processor.py's
_build_measure_starts_ms: `if not time_signatures: return []`). All of these
drills are actually 4/4, so this assumes 4/4 for any reference still missing
time signature data and recomputes measure_starts_ms from the tempo_changes/
total_ticks/ticks_per_beat already stored in timing_metadata -- no MIDI file
needed.

Run as `python scripts/backfill_reference_timing_metadata.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.db.models import ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.midi_processor import MidiProcessor  # noqa: E402

ASSUMED_TIME_SIGNATURE = {"tick": 0, "numerator": 4, "denominator": 4}


def main() -> None:
    processor = MidiProcessor("")
    session = get_session_factory()()
    try:
        references = session.scalars(select(ReferencePiece)).all()
        updated = 0
        skipped = 0
        for reference in references:
            original = reference.timing_metadata or {}
            if original.get("time_signatures"):
                continue

            ticks_per_beat = original.get("ticks_per_beat")
            total_ticks = original.get("total_ticks")
            tempo_changes = original.get("tempo_changes") or []
            if not ticks_per_beat or not total_ticks:
                print(f"Skipping {reference.title!r} ({reference.id}): missing ticks_per_beat/total_ticks")
                skipped += 1
                continue

            measure_starts_ms = processor._build_measure_starts_ms(
                ticks_per_beat=ticks_per_beat,
                total_ticks=total_ticks,
                time_signatures=[dict(ASSUMED_TIME_SIGNATURE)],
                tempo_changes=tempo_changes,
            )
            # Build a fresh dict (not a mutated alias of `original`) so SQLAlchemy's
            # before/after comparison actually sees a change on this JSON column.
            metadata = dict(original)
            metadata["time_signatures"] = [dict(ASSUMED_TIME_SIGNATURE)]
            metadata["measure_starts_ms"] = measure_starts_ms
            reference.timing_metadata = metadata
            flag_modified(reference, "timing_metadata")
            updated += 1
            print(f"Updated {reference.title!r}: {len(measure_starts_ms)} measure starts (assumed 4/4)")

        session.commit()
        print(f"Done. Updated {updated}, skipped {skipped}, unchanged {len(references) - updated - skipped}.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

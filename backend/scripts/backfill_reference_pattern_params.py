#!/usr/bin/env python3
"""Backfill pattern_family/pattern_params onto existing scale/arpeggio drill references.

The 36 legacy hand-authored drill MIDI files (12 keys x {scale, arp_lh,
arp_rh}) predate app.alignment.pattern_catalog's interval-pattern definitions.
This stamps each one that is an EXACT rendering of a cataloged pattern with
the (family, params) identity app.services.pattern_reference_service needs to
resolve future recognized drills onto these same rows -- without touching
their notes at all, so the ~500 existing segments referencing them keep their
history untouched.

For each reference, tries every (family, tail_trim) combination in
app.alignment.pattern_catalog.FAMILIES against synthesize_pattern_notes, using
the row's own first note as start_pitch and round((max_pitch - start_pitch) /
12) as octaves. A row is stamped ONLY on an exact match -- pitch, onset,
duration, and velocity equal for every single note, in order. Anything that
doesn't match exactly (the 26 real repertoire references) is reported and left
completely alone; this script never guesses or approximates a match.

Run as `python scripts/backfill_reference_pattern_params.py`.
"""

from __future__ import annotations

import sys
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.alignment.pattern_catalog import FAMILIES, PatternFamily, PatternMatch  # noqa: E402
from app.alignment.pattern_matching import synthesize_pattern_notes  # noqa: E402
from app.db.models import ReferenceNote, ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.pattern_reference_service import pattern_params_for  # noqa: E402

# tail_trim=0 covers a clean drill that returns to the root; 1 and 2 cover the
# legacy arp files' own one-note-short convention (see
# pattern_matching.pattern_pitches' docstring) plus one extra step of headroom
# in case a future hand-authored file trims further. Never guessed beyond
# this -- see the module docstring's "exact match only" requirement.
_TAIL_TRIM_RANGE = range(3)


def _notes_match_exactly(candidate, stored: list[ReferenceNote]) -> bool:
    if len(candidate) != len(stored):
        return False
    return all(
        c.pitch == s.pitch and c.onset == s.onset and c.duration == s.duration and c.velocity == s.velocity
        for c, s in zip(candidate, stored)
    )


def _find_exact_match(
    stored_notes: list[ReferenceNote],
) -> tuple[PatternFamily, int, int] | None:
    """Return (family, octaves, tail_trim) on an exact, unambiguous match, else None."""
    start_pitch = stored_notes[0].pitch
    max_pitch = max(note.pitch for note in stored_notes)
    octaves = round((max_pitch - start_pitch) / 12)
    if octaves <= 0:
        return None

    found: list[tuple[PatternFamily, int, int]] = []
    for family, tail_trim in product(FAMILIES, _TAIL_TRIM_RANGE):
        candidate = synthesize_pattern_notes(family, start_pitch, octaves, tail_trim=tail_trim)
        if _notes_match_exactly(candidate, stored_notes):
            found.append((family, octaves, tail_trim))

    if not found:
        return None
    if len(found) > 1:
        combos = ", ".join(f"{fam.name}/tail_trim={tt}" for fam, _, tt in found)
        print(f"  ambiguous match ({combos}) -- skipping rather than guessing")
        return None
    return found[0]


def main() -> None:
    session = get_session_factory()()
    try:
        references = session.scalars(select(ReferencePiece)).all()
        stamped = 0
        skipped = 0
        for reference in references:
            stored_notes = sorted(reference.notes, key=lambda note: note.note_index)
            if not stored_notes:
                print(f"Skipping {reference.title!r} ({reference.id}): no notes")
                skipped += 1
                continue

            result = _find_exact_match(stored_notes)
            if result is None:
                print(f"Skipping {reference.title!r} ({reference.id}): no exact pattern match")
                skipped += 1
                continue

            family, octaves, tail_trim = result
            start_pitch = stored_notes[0].pitch
            # PatternMatch is only a vehicle for pattern_params_for's sake here
            # -- note_indices/start_time/end_time/confidence describe a live
            # detection in a practice and have no meaning for a standalone
            # reference row, so they're filled with inert placeholders.
            match = PatternMatch(
                family=family.name,
                tonic_pc=start_pitch % 12,
                start_pitch=start_pitch,
                octaves=octaves,
                note_indices=(),
                start_time=0.0,
                end_time=0.0,
                confidence=1.0,
            )
            reference.pattern_family = family.name
            reference.pattern_params = pattern_params_for(
                match,
                octaves=octaves,
                repeat_apex=family.repeat_apex,
                tail_trim=tail_trim,
            )
            flag_modified(reference, "pattern_params")
            stamped += 1
            print(
                f"Stamped {reference.title!r}: family={family.name}, start_pitch={start_pitch}, "
                f"octaves={octaves}, tail_trim={tail_trim}"
            )

        session.commit()
        print(f"Done. Stamped {stamped}, skipped {skipped}, total {len(references)}.")
    finally:
        session.close()


if __name__ == "__main__":
    main()

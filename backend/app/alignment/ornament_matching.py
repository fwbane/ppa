"""Attach leftover performed notes to the score ornament they realize.

``fine_align`` pairs each score note with at most one performed note, so a
trill's other attacks come out unmatched and would be reported as extra notes.
A score marks the ornament on one note; here every unmatched performed note
that falls inside that note's time span, on its pitch or a neighbour, is
assigned to it. Nothing already matched is touched.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping
from statistics import median

from app.schemas.note import NoteEvent

# Performers start an ornament slightly early or let it run slightly over.
_LEAD_MS = 120.0
_TAIL_MS = 60.0
_UPPER = frozenset({0, 1, 2})
_LOWER = frozenset({0, -1, -2})
_BOTH = _UPPER | _LOWER

# Semitone offsets from the written note that each sign may produce. Trills
# include the lower neighbour for the usual closing turn.
_OFFSETS: dict[str, frozenset[int]] = {
    "trill-mark": _BOTH,
    "inverted-mordent": _BOTH,
    "shake": _BOTH,
    "mordent": _LOWER,
    "tremolo": frozenset({0}),
}


def match_ornaments(
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    pairs: list[tuple[int, int]],
    ornaments: Mapping[int, str],
) -> dict[int, int]:
    """Return ``{practice_idx: ref_idx}`` for notes absorbed by an ornament.

    ``ornaments`` maps reference note index to its MusicXML ornament name.
    """
    if not pairs or not ornaments:
        return {}
    matched_practice = {practice_idx for practice_idx, _ in pairs}
    practice_by_ref = {ref_idx: practice_idx for practice_idx, ref_idx in pairs}
    anchors = _time_anchors(practice_notes, reference_notes, pairs)

    assigned: dict[int, tuple[float, int]] = {}
    for ref_idx, sign in ornaments.items():
        note = reference_notes[ref_idx]
        if not anchors[0][0] <= note.onset <= anchors[-1][0]:
            continue  # outside the part of the score that was played
        start = _map_time(anchors, note.onset)
        end = _map_time(anchors, note.onset + note.duration)
        own = practice_by_ref.get(ref_idx)
        if own is not None:
            start = min(start, practice_notes[own].onset)
        offsets = _OFFSETS.get(sign, _BOTH)
        for idx, played in enumerate(practice_notes):
            if idx in matched_practice or not start - _LEAD_MS <= played.onset <= end + _TAIL_MS:
                continue
            offset = played.pitch - note.pitch
            if offset not in offsets:
                continue
            # Two ornaments can overlap; the closer pitch, then time, wins.
            cost = abs(offset) + abs(played.onset - start) / max(end - start, 1.0)
            if idx not in assigned or cost < assigned[idx][0]:
                assigned[idx] = (cost, ref_idx)
    return {idx: ref_idx for idx, (_, ref_idx) in assigned.items()}


def _time_anchors(
    practice_notes: list[NoteEvent], reference_notes: list[NoteEvent], pairs: list[tuple[int, int]]
) -> list[tuple[float, float]]:
    """(reference onset, median performed onset) per matched onset, in order."""
    by_onset: dict[float, list[float]] = {}
    for practice_idx, ref_idx in pairs:
        by_onset.setdefault(reference_notes[ref_idx].onset, []).append(practice_notes[practice_idx].onset)
    return [(onset, median(times)) for onset, times in sorted(by_onset.items())]


def _map_time(anchors: list[tuple[float, float]], ref_time: float) -> float:
    """Piecewise-linear reference-to-performance time, extended at the ends."""
    if len(anchors) == 1:
        return anchors[0][1] + (ref_time - anchors[0][0])
    right = min(max(bisect_left(anchors, (ref_time,)), 1), len(anchors) - 1)
    (r0, p0), (r1, p1) = anchors[right - 1], anchors[right]
    return p0 + (ref_time - r0) * (p1 - p0) / (r1 - r0)

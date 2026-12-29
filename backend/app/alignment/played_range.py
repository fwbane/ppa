"""Find which stretch of a piece was actually played.

Alignment pairs every note it plausibly can, so a take that stops halfway
usually leaves a trail of stray pairs across the bars that were never reached.
Read literally, those pairs say "played to the end, almost all of it missed".
"""

from __future__ import annotations

from app.schemas.note import NoteEvent

# A score moment counts for the stretch when more than half its notes were
# played correctly, and against it otherwise.
_BREAK_EVEN = 0.5
# Only cut an end that is worth at least this many entirely missed moments --
# about a bar of continuous sixteenths. A messy ending stays in and is scored
# as mistakes; an unplayed remainder does not.
_MIN_MISSED_MOMENTS = 12


def limit_to_played_range(
    pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
) -> list[tuple[int, int]]:
    """Drop ``(practice_idx, ref_idx)`` pairs beyond the ends of the played stretch.

    The played stretch is the one with the largest surplus of correct over
    missed moments. Holes in the middle are never cut.
    """
    if not pairs:
        return pairs
    correct = {ref for practice, ref in pairs if practice_notes[practice].pitch == reference_notes[ref].pitch}
    by_onset: dict[float, list[int]] = {}
    for index, note in enumerate(reference_notes):
        by_onset.setdefault(note.onset, []).append(index)
    onsets = sorted(by_onset)
    values = [
        sum(index in correct for index in by_onset[onset]) / len(by_onset[onset]) - _BREAK_EVEN for onset in onsets
    ]

    start, end = _best_stretch(values)
    if -sum(values[:start]) < _MIN_MISSED_MOMENTS * _BREAK_EVEN:
        start = 0
    if -sum(values[end + 1 :]) < _MIN_MISSED_MOMENTS * _BREAK_EVEN:
        end = len(onsets) - 1
    return [pair for pair in pairs if onsets[start] <= reference_notes[pair[1]].onset <= onsets[end]]


def _best_stretch(values: list[float]) -> tuple[int, int]:
    """First and last index of the contiguous run with the largest sum."""
    best, best_range = float("-inf"), (0, len(values) - 1)
    total, start = 0.0, 0
    for index, value in enumerate(values):
        if total <= 0:
            total, start = 0.0, index
        total += value
        if total > best:
            best, best_range = total, (start, index)
    return best_range

"""How far each note's loudness strays from the line it belongs to.

The same idea as the tempo curve: a smooth curve through the velocities of the
neighbouring notes *of the same line* gives the loudness to expect, so a
crescendo is not an error and a louder melody is not compared with a quieter
accompaniment. What is left over is the note that stuck out or dropped out.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping

import numpy as np

from app.schemas.note import NoteEvent
from app.services.smoothing import MIN_POINTS, smooth_leave_one_out

# A line silent for this long (reference time) starts afresh.
_LINE_GAP_MS = 2000.0
# Without voices from a score, how far a line may leap and stay the same line.
_MAX_LEAP_SEMITONES = 9
_NOISE_FLOOR = 3.0  # MIDI velocity
_CHORD_WINDOW_MS = 15.0


def fit_velocity_deviations(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    voices: Mapping[int, Hashable] | None = None,
) -> dict[int, float]:
    """Played minus expected velocity by practice index, for notes that have a line.

    ``voices`` maps reference index to the score's voice; notes without one are
    joined into lines by register.
    """
    deviations: dict[int, float] = {}
    for line in _lines(ordered_alignment_pairs, reference_notes, voices or {}):
        for passage in _split_at_gaps(line, reference_notes):
            if len(passage) < MIN_POINTS:
                continue
            x = np.array([reference_notes[ref_idx].onset for _, ref_idx in passage])
            y = np.array([float(practice_notes[practice_idx].velocity) for practice_idx, _ in passage])
            fitted, _ = smooth_leave_one_out(x, y, max_degree=1, noise_floor=_NOISE_FLOOR)
            for (practice_idx, _), played, expected in zip(passage, y, np.clip(fitted, 0.0, 127.0)):
                deviations[practice_idx] = float(played - expected)
    return deviations


def _lines(pairs, reference_notes, voices) -> list[list[tuple[int, int]]]:
    """Split the pairs (sorted by reference onset) into one-note-at-a-time lines."""
    moments: list[tuple[float, list[tuple[int, int]]]] = []
    for pair in pairs:
        onset = reference_notes[pair[1]].onset
        if moments and onset - moments[-1][0] < _CHORD_WINDOW_MS:
            moments[-1][1].append(pair)
        else:
            moments.append((onset, [pair]))

    by_voice: dict[tuple[Hashable, int], list[tuple[int, int]]] = {}
    by_register: list[list[tuple[int, int]]] = []
    for onset, moment in moments:
        moment.sort(key=lambda pair: -reference_notes[pair[1]].pitch)
        depth: dict[Hashable, int] = {}
        taken: set[int] = set()
        for pair in moment:
            voice = voices.get(pair[1])
            if voice is not None:
                # The inner notes of a chord are their own lines: they are
                # usually meant to be quieter than its top note.
                rank = depth.get(voice, 0)
                depth[voice] = rank + 1
                by_voice.setdefault((voice, rank), []).append(pair)
                continue
            pitch = reference_notes[pair[1]].pitch
            near = [
                (abs(reference_notes[line[-1][1]].pitch - pitch), number)
                for number, line in enumerate(by_register)
                if number not in taken and onset - reference_notes[line[-1][1]].onset <= _LINE_GAP_MS
            ]
            leap, number = min(near, default=(_MAX_LEAP_SEMITONES + 1, -1))
            if leap > _MAX_LEAP_SEMITONES:
                by_register.append([])
                number = len(by_register) - 1
            by_register[number].append(pair)
            taken.add(number)
    return [*by_voice.values(), *by_register]


def _split_at_gaps(line, reference_notes) -> list[list[tuple[int, int]]]:
    passages = [[line[0]]]
    for before, pair in zip(line, line[1:]):
        if reference_notes[pair[1]].onset - reference_notes[before[1]].onset > _LINE_GAP_MS:
            passages.append([])
        passages[-1].append(pair)
    return passages

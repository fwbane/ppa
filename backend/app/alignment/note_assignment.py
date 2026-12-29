"""Resolve final note-to-note pairs from a chord-level time correspondence.

Coarse chord grouping only has to get the rough timing right (see
chord_grouping.py); this module re-derives the actual pairing from raw
note times and pitches within a time window around a mapped chord time,
independent of which performance chord-group a note happened to fall
into. Group sizes are tiny (a handful of notes), so scipy's exact Hungarian
solver is effectively free, and it correctly leaves unmatched reference
notes as "missed" and unmatched practice notes as "extra" rather than
forcing an implausible pairing.
"""

from __future__ import annotations

from scipy.optimize import linear_sum_assignment

from app.alignment.chord_grouping import NoteChord
from app.schemas.note import NoteEvent


def assign_notes_for_chord_pair(
    reference_chord: NoteChord,
    reference_notes: list[NoteEvent],
    practice_notes: list[NoteEvent],
    mapped_time: float,
    window_ms: float = 200.0,
    max_pitch_distance: float = 12.0,
    time_weight: float = 0.02,
) -> list[tuple[int, int]]:
    """Pair a reference chord's notes to nearby practice notes by pitch.

    Returns ``(practice_idx, ref_idx)`` pairs. ``practice_notes`` is
    searched by a time window around ``mapped_time``, not scoped to any
    particular performance chord group, so an upstream grouping mistake
    cannot corrupt the final pairing.
    """
    candidate_indices = [
        idx
        for idx, note in enumerate(practice_notes)
        if abs(note.onset - mapped_time) <= window_ms
    ]
    ref_indices = list(reference_chord.note_indices)
    if not candidate_indices or not ref_indices:
        return []

    cost = _build_cost_matrix_with_rejection(
        reference_notes=reference_notes,
        practice_notes=practice_notes,
        ref_indices=ref_indices,
        candidate_indices=candidate_indices,
        mapped_time=mapped_time,
        time_weight=time_weight,
        reject_cost=max_pitch_distance,
    )
    row_order, col_order = linear_sum_assignment(cost)

    num_ref, num_candidates = len(ref_indices), len(candidate_indices)
    pairs: list[tuple[int, int]] = []
    for row, col in zip(row_order, col_order):
        if row >= num_ref or col >= num_candidates:
            continue  # matched to (or from) a "leave unmatched" dummy slot
        pairs.append((candidate_indices[col], ref_indices[row]))
    return pairs


def _build_cost_matrix_with_rejection(
    *,
    reference_notes: list[NoteEvent],
    practice_notes: list[NoteEvent],
    ref_indices: list[int],
    candidate_indices: list[int],
    mapped_time: float,
    time_weight: float,
    reject_cost: float,
) -> list[list[float]]:
    """Square cost matrix that lets a note go unmatched instead of forcing a bad pair.

    Plain rectangular Hungarian assignment must use every row or column of
    the smaller side, which can force a genuinely unrelated note into the
    solution and drag a real match down with it. Padding with a dedicated
    "reject" slot per note (cost = reject_cost) lets the solver choose to
    leave a note unmatched whenever every real candidate is worse than that.
    """
    num_ref, num_candidates = len(ref_indices), len(candidate_indices)
    size = num_ref + num_candidates
    big = (reject_cost * 10.0) + 1.0

    matrix = [[big] * size for _ in range(size)]
    for row, ref_idx in enumerate(ref_indices):
        for col, practice_idx in enumerate(candidate_indices):
            matrix[row][col] = _pair_cost(
                reference_note=reference_notes[ref_idx],
                practice_note=practice_notes[practice_idx],
                mapped_time=mapped_time,
                time_weight=time_weight,
            )
        matrix[row][num_candidates + row] = reject_cost
    for col in range(num_candidates):
        matrix[num_ref + col][col] = reject_cost
    for row in range(num_ref, size):
        for col in range(num_candidates, size):
            matrix[row][col] = 0.0
    return matrix


def _pair_cost(
    *,
    reference_note: NoteEvent,
    practice_note: NoteEvent,
    mapped_time: float,
    time_weight: float,
) -> float:
    pitch_distance = abs(reference_note.pitch - practice_note.pitch)
    time_distance = abs(practice_note.onset - mapped_time)
    return pitch_distance + (time_weight * time_distance)


def rescue_rolled_notes(
    reference_chords: list[NoteChord],
    reference_notes: list[NoteEvent],
    practice_notes: list[NoteEvent],
    pairs: list[tuple[int, int]],
    max_gap_ms: float = 300.0,
) -> list[tuple[int, int]]:
    """Pair the rest of slowly rolled chords; returns the additional pairs.

    A slow roll outlasts the fixed window around the chord's mapped time, so
    its later notes come out both "missed" and "extra". Starting from the chord
    notes that did match, follow the roll: an unmatched note of the chord takes
    an unmatched played note of exactly the same pitch, as long as each is
    within ``max_gap_ms`` of a chord note already found.
    """
    practice_by_ref = {ref_idx: practice_idx for practice_idx, ref_idx in pairs}
    free_by_pitch: dict[int, list[int]] = {}
    matched_practice = set(practice_by_ref.values())
    for idx, note in enumerate(practice_notes):
        if idx not in matched_practice:
            free_by_pitch.setdefault(note.pitch, []).append(idx)

    rescued: list[tuple[int, int]] = []
    for chord in reference_chords:
        missing = {idx for idx in chord.note_indices if idx not in practice_by_ref}
        found = [practice_notes[practice_by_ref[idx]].onset for idx in chord.note_indices if idx in practice_by_ref]
        while missing and found:
            options = [
                (min(abs(practice_notes[idx].onset - onset) for onset in found), idx, ref_idx)
                for ref_idx in missing
                for idx in free_by_pitch.get(reference_notes[ref_idx].pitch, ())
            ]
            gap, practice_idx, ref_idx = min(options, default=(max_gap_ms + 1.0, -1, -1))
            if gap > max_gap_ms:
                break
            rescued.append((practice_idx, ref_idx))
            missing.discard(ref_idx)
            free_by_pitch[practice_notes[practice_idx].pitch].remove(practice_idx)
            found.append(practice_notes[practice_idx].onset)
    return rescued

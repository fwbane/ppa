"""Group note events into chord-events for alignment.

The reference and performance sequences get different grouping strategies
because they have different reliability: reference MIDI is clean/quantized,
so a fixed onset window is a trustworthy definition of "these pitches are
one chord." A human performance can roll a chord across an arbitrary span,
so grouping instead relies on pitch-distinctness (a chord can't repeat a
key) with a generous span cap, rather than a single onset-window threshold
that would have to simultaneously tolerate slow rolls and reject fast runs.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.note import NoteEvent


@dataclass(frozen=True)
class NoteChord:
    """A group of note events treated as one alignment unit."""

    pitches: frozenset[int]
    onset: float
    note_indices: tuple[int, ...]


def group_reference_chords(notes: list[NoteEvent], window_ms: float = 30.0) -> list[NoteChord]:
    """Group reference notes using a fixed onset window (clean/quantized data)."""
    ordered = sorted(enumerate(notes), key=lambda item: (item[1].onset, item[1].pitch))
    if not ordered:
        return []

    chords: list[NoteChord] = []
    group: list[tuple[int, NoteEvent]] = [ordered[0]]
    group_start_onset = ordered[0][1].onset
    for idx, note in ordered[1:]:
        if (note.onset - group_start_onset) <= window_ms:
            group.append((idx, note))
            continue
        chords.append(_chord_from_group(group))
        group = [(idx, note)]
        group_start_onset = note.onset
    chords.append(_chord_from_group(group))
    return chords


def group_performance_chords(
    notes: list[NoteEvent],
    max_adjacent_gap_ms: float = 70.0,
    max_span_ms: float = 350.0,
) -> list[NoteChord]:
    """Group performance notes by pitch-distinctness with a span cap.

    A repeated pitch is a hard signal that the next note/chord has started
    (a chord cannot contain the same key twice), so this tells apart a
    dramatically-broken chord (distinct pitches, longer span, one group)
    from a fast repeated-note/trill passage (repeats immediately, splits).

    Pitch-distinctness alone isn't enough, though: a fast melodic run also
    never repeats a pitch within a few notes, so it would otherwise pass as
    one long "chord" if only the span cap were checked. The adjacent-gap
    check (distance from the *previous* note, not the group's start) is the
    primary simultaneity signal; a genuinely rolled chord has small gaps
    between each of its notes even if its total span is large, while a
    scale/arpeggio run has each note further from its immediate neighbor.
    ``max_span_ms`` remains only as an outer bound on how long one rolled
    chord can stretch.
    """
    ordered = sorted(enumerate(notes), key=lambda item: (item[1].onset, item[1].pitch))
    if not ordered:
        return []

    chords: list[NoteChord] = []
    group: list[tuple[int, NoteEvent]] = [ordered[0]]
    group_pitches: set[int] = {ordered[0][1].pitch}
    group_start_onset = ordered[0][1].onset
    for idx, note in ordered[1:]:
        would_repeat = note.pitch in group_pitches
        adjacent_gap = note.onset - group[-1][1].onset
        would_exceed_adjacent_gap = adjacent_gap > max_adjacent_gap_ms
        would_exceed_span = (note.onset - group_start_onset) > max_span_ms
        if would_repeat or would_exceed_adjacent_gap or would_exceed_span:
            chords.append(_chord_from_group(group))
            group = [(idx, note)]
            group_pitches = {note.pitch}
            group_start_onset = note.onset
            continue
        group.append((idx, note))
        group_pitches.add(note.pitch)
    chords.append(_chord_from_group(group))
    return chords


def _chord_from_group(group: list[tuple[int, NoteEvent]]) -> NoteChord:
    return NoteChord(
        pitches=frozenset(note.pitch for _, note in group),
        onset=min(note.onset for _, note in group),
        note_indices=tuple(idx for idx, _ in group),
    )

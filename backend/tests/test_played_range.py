from __future__ import annotations

import random

import pytest

from app.alignment.base import ReferencePiece
from app.alignment.played_range import limit_to_played_range
from app.schemas.note import NoteEvent
from app.services.practice_ingestion_service import detect_piece_boundaries


def _notes(pitches, start=0.0, step=150.0) -> list[NoteEvent]:
    return [
        NoteEvent(note_id=str(i), pitch=p, onset=start + i * step, duration=step * 0.9, velocity=64)
        for i, p in enumerate(pitches)
    ]


def _piece(seed: int, length: int = 240) -> list[int]:
    rng = random.Random(seed)
    return [rng.randint(40, 84) for _ in range(length)]


@pytest.mark.parametrize("stop", [40, 120, 200])  # before, at and after the middle
def test_stray_pairs_after_the_stop_are_dropped(stop):
    reference = _notes(_piece(1))
    pairs = [(i, i) for i in range(stop)] + [(i, i) for i in range(stop + 5, 240, 9)]
    assert limit_to_played_range(pairs, reference, reference) == [(i, i) for i in range(stop)]


def test_a_late_start_is_cut_like_an_early_stop():
    reference = _notes(_piece(1))
    pairs = [(3, 3), (50, 50)] + [(i, i) for i in range(150, 240)]
    assert limit_to_played_range(pairs, reference, reference) == [(i, i) for i in range(150, 240)]


def test_messy_endings_and_holes_in_the_middle_are_kept():
    reference = _notes(_piece(1))
    messy_end = [(i, i) for i in range(240) if i < 225 or i % 3 == 0]
    hole = [(i, i) for i in range(240) if not 80 <= i < 140]
    assert limit_to_played_range(messy_end, reference, reference) == messy_end
    assert limit_to_played_range(hole, reference, reference) == hole


def test_abandoned_take_ends_where_playing_stopped_and_next_piece_is_found():
    first, second = _piece(1), _piece(2)
    noise = _piece(3, 60)
    played = first[:130] + noise + second
    practice = _notes(played)
    library = [
        ReferencePiece(reference_id="first", notes=_notes(first), title="first"),
        ReferencePiece(reference_id="second", notes=_notes(second), title="second"),
    ]
    found = {b.reference_id: b for b in detect_piece_boundaries(practice, library)}
    assert set(found) == {"first", "second"}
    assert abs(found["first"].end_time - 130 * 150.0) < 13 * 150.0
    assert abs(found["second"].start_time - 190 * 150.0) < 13 * 150.0

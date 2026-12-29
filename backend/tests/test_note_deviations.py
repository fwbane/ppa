"""Evenness, dynamics, togetherness and trill length, on playing with known flaws."""

from __future__ import annotations

import pytest

from app.schemas.note import NoteEvent
from app.services.performance_analyzer import PerformanceAnalyzer, ReferenceLayout


def _note(pitch: int, onset: float, duration: float = 100.0, velocity: int = 64) -> NoteEvent:
    return NoteEvent(note_id=f"{pitch}@{onset}", pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def _measure(practice, reference, **kwargs):
    summary: dict = {}
    pairs = kwargs.pop("pairs", [(i, i) for i in range(len(reference))])
    analyzer = PerformanceAnalyzer()
    notes = analyzer.calculate_note_metrics(practice, reference, pairs, timing_summary=summary, **kwargs)
    by_ref = {note.ref_note_index: note for note in notes if note.ref_note_index is not None}
    return [by_ref[i] for i in sorted(by_ref)], analyzer.aggregate_performance_stats(notes, reference), summary


def _line(onsets, velocities=None):
    return [_note(60 + i % 5, t, velocity=velocities[i] if velocities else 64) for i, t in enumerate(onsets)]


STEADY = [i * 250.0 for i in range(40)]


@pytest.mark.parametrize("scale", [0.5, 1.0, 2.0])
def test_evenness_does_not_depend_on_how_the_score_is_notated(scale):
    played = [1000.0 + t + (15.0 if i % 3 == 0 else 0.0) for i, t in enumerate(STEADY)]
    _, stats, _ = _measure(_line(played), _line([t * scale for t in STEADY]))
    _, same, _ = _measure(_line(played), _line(STEADY))
    assert stats.avg_tempo_evenness == pytest.approx(same.avg_tempo_evenness, abs=1e-4)
    assert 0.9 < stats.avg_tempo_evenness < 0.99


def test_gradual_slowing_is_even():
    played = [t + t * t / 20000.0 for t in STEADY]
    _, stats, _ = _measure(_line(played), _line(STEADY))
    assert stats.avg_tempo_evenness > 0.99


def test_early_note_is_hurried_and_the_next_step_dragged():
    played = list(STEADY)
    played[20] -= 50.0
    notes, _, _ = _measure(_line(played), _line(STEADY))
    assert notes[20].tempo_ratio_delta == pytest.approx(0.2, abs=0.02)
    assert notes[21].tempo_ratio_delta == pytest.approx(-0.2, abs=0.02)
    assert abs(notes[30].tempo_ratio_delta) < 0.01


def test_step_over_a_stop_is_not_measured_and_durations_after_it_are_right():
    played = [t + (3000.0 if i >= 20 else 0.0) for i, t in enumerate(STEADY)]
    notes, _, _ = _measure(_line(played), _line(STEADY))
    assert notes[0].tempo_evenness is None and notes[20].tempo_evenness is None
    assert notes[21].tempo_evenness == pytest.approx(1.0)
    assert max(abs(note.duration_error) for note in notes) < 1e-3


def test_crescendo_is_smooth_and_a_loud_note_stands_alone():
    velocities = [40 + i for i in range(40)]
    notes, _, _ = _measure(_line(STEADY, velocities), _line(STEADY))
    assert max(abs(note.velocity_deviation) for note in notes) < 0.01
    velocities[20] += 25
    notes, _, _ = _measure(_line(STEADY, velocities), _line(STEADY))
    assert notes[20].velocity_deviation == pytest.approx(25.0, abs=0.5)
    assert max(abs(n.velocity_deviation) for i, n in enumerate(notes) if i != 20) < 3.0


@pytest.mark.parametrize("with_voices", [True, False])
def test_loud_melody_over_soft_accompaniment_is_even(with_voices):
    onsets = [t for t in STEADY for _ in (0, 1)]
    reference = [_note((48, 76)[i % 2], t) for i, t in enumerate(onsets)]
    practice = [_note((48, 76)[i % 2], t, velocity=(40, 90)[i % 2]) for i, t in enumerate(onsets)]
    layout = ReferenceLayout(voices={i: i % 2 for i in range(len(onsets))}) if with_voices else None
    notes, stats, _ = _measure(practice, reference, layout=layout)
    assert all(note.velocity_deviation == pytest.approx(0.0, abs=1e-6) for note in notes)
    assert stats.avg_dynamic_jerkiness == pytest.approx(0.0, abs=1e-6)


def _chords(spread_ms: list[float], count: int = 8):
    """C-E-G-C chords, the lower two notes in the left hand."""
    reference, practice = [], []
    for chord in range(count):
        for pitch, delay in zip((48, 52, 67, 72), spread_ms):
            reference.append(_note(pitch, chord * 1000.0, 900.0))
            practice.append(_note(pitch, chord * 1000.0 + delay, 900.0))
    staves = {i: 2 if i % 4 < 2 else 1 for i in range(len(reference))}
    return practice, reference, ReferenceLayout(staves=staves)


def test_hands_apart_and_togetherness():
    practice, reference, layout = _chords([0.0, 0.0, 20.0, 20.0])
    notes, stats, summary = _measure(practice, reference, layout=layout)
    assert (summary["hand_gap_ms"], summary["hand_lag_ms"]) == (20.0, 20.0)
    assert notes[0].chord_offset == pytest.approx(-10.0)
    assert stats.avg_togetherness == pytest.approx(0.8)


def test_rolls_are_not_scored_but_a_ragged_chord_is():
    practice, reference, layout = _chords([0.0, 50.0, 100.0, 150.0])
    _, stats, summary = _measure(practice, reference, layout=layout)
    assert stats.avg_togetherness is None and summary["hand_gap_ms"] is None
    practice, reference, layout = _chords([0.0, 120.0, 30.0, 90.0])
    _, stats, _ = _measure(practice, reference, layout=layout)
    assert stats.avg_togetherness < 0.3


def test_written_arpeggio_is_never_scored():
    practice, reference, layout = _chords([0.0, 10.0, 20.0, 30.0])
    layout = ReferenceLayout(staves=layout.staves, arpeggiated=frozenset(range(len(reference))))
    assert _measure(practice, reference, layout=layout)[1].avg_togetherness is None


def test_togetherness_of_a_single_line_is_not_applicable():
    assert _measure(_line(STEADY), _line(STEADY))[1].avg_togetherness is None


def test_trill_lasts_until_its_last_release():
    reference = _line(STEADY)
    reference[20] = _note(reference[20].pitch, STEADY[20], 1000.0)
    reference[21:] = [_note(60, 5000.0 + 1000.0 + i * 250.0) for i in range(10)]
    practice = [note.model_copy() for note in reference]
    practice[20] = _note(reference[20].pitch, 5000.0, 90.0)
    attacks = [_note(reference[20].pitch + i % 2, 5000.0 + i * 100.0, 100.0) for i in range(1, 10)]
    ornaments = {len(practice) + i: 20 for i in range(len(attacks))}
    pairs = [(i, i) for i in range(len(reference))]
    notes, _, _ = _measure([*practice, *attacks], reference, pairs=pairs, ornament_map=ornaments)
    assert notes[20].duration_error == pytest.approx(0.0, abs=5.0)

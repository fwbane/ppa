from __future__ import annotations

import random

import pytest

from app.alignment.chord_grouping import NoteChord
from app.alignment.dtw_aligner import ChordSequenceAligner
from app.alignment.note_assignment import rescue_rolled_notes
from app.schemas.note import NoteEvent
from app.services.performance_analyzer import PerformanceAnalyzer
from app.services.practice_ingestion_service import infer_performed_at
from app.services.tempo_curve import fit_tempo_curve


def _note(pitch: int, onset: float, duration: float = 200.0) -> NoteEvent:
    return NoteEvent(note_id=f"{pitch}@{onset}", pitch=pitch, onset=onset, duration=duration, velocity=64)


def _fit(ref_onsets, played_onsets, **kwargs):
    reference = [_note(60 + i % 12, onset) for i, onset in enumerate(ref_onsets)]
    practice = [_note(60 + i % 12, onset) for i, onset in enumerate(played_onsets)]
    return fit_tempo_curve([(i, i) for i in range(len(reference))], practice, reference, **kwargs)


STEADY = [i * 250.0 for i in range(60)]


def test_steady_playing_at_another_tempo_has_no_error():
    curve = _fit(STEADY, [1000.0 + 1.7 * t for t in STEADY])
    assert max(map(abs, curve.timing_error.values())) < 1e-6
    assert (curve.pause_count, round(curve.tempo_variation_percent, 6)) == (0, 0.0)


@pytest.mark.parametrize("position", [1, 2, 30, 57, 58])
@pytest.mark.parametrize("shift", [-40.0, 40.0, 120.0])
def test_one_misplaced_note_gets_its_full_error_and_neighbours_none(position, shift):
    played = list(STEADY)
    played[position] += shift
    errors = _fit(STEADY, played).timing_error
    assert errors[position] == pytest.approx(shift, abs=abs(shift) * 0.1)
    assert max(abs(e) for i, e in errors.items() if i != position) < abs(shift) * 0.25


def test_gradual_tempo_change_is_reported_as_variation_not_error():
    # Slows steadily to about 1.6x the starting note length.
    played, now = [], 0.0
    for i in range(60):
        played.append(now)
        now += 250.0 * (1.0 + 0.01 * i)
    curve = _fit(STEADY, played)
    assert max(map(abs, curve.timing_error.values())) < 15.0
    assert curve.tempo_variation_percent > 10.0


def test_random_unevenness_is_recovered_at_its_true_size():
    rng = random.Random(3)
    jitter = [rng.gauss(0.0, 20.0) for _ in STEADY]
    errors = _fit(STEADY, [t + j for t, j in zip(STEADY, jitter)]).timing_error
    measured = sum(abs(e) for e in errors.values()) / len(errors)
    true = sum(map(abs, jitter)) / len(jitter)
    assert 0.9 * true < measured < 1.4 * true


def test_a_pause_is_counted_and_does_not_smear_over_its_neighbours():
    curve = _fit(STEADY, [t + (3000.0 if i >= 30 else 0.0) for i, t in enumerate(STEADY)])
    assert curve.pause_count == 1
    assert max(map(abs, curve.timing_error.values())) < 1e-6


def test_rolled_chord_is_on_time_when_the_beat_falls_inside_the_roll():
    reference = [_note(62, t) for t in STEADY]
    practice = [_note(62, t) for t in STEADY]
    chord = [48, 52, 55]
    for k, pitch in enumerate(chord):
        reference.append(_note(pitch, STEADY[30]))
        practice.append(_note(pitch, STEADY[30] + 80.0 * (k + 1)))
    pairs = sorted(((i, i) for i in range(len(reference))), key=lambda p: reference[p[1]].onset)
    assert max(map(abs, fit_tempo_curve(pairs, practice, reference).timing_error.values())) < 1e-3


def test_trill_is_timed_from_its_first_attack():
    curve = _fit(STEADY, [t + (90.0 if i == 30 else 0.0) for i, t in enumerate(STEADY)], onset_overrides={30: STEADY[30]})
    assert curve.timing_error[30] == pytest.approx(0.0, abs=1e-6)


def test_slowly_rolled_chord_is_matched_in_full():
    melody = [60, 62, 64, 65, 67, 69, 71, 72]
    chord = [36, 43, 52, 55, 76]
    reference = [_note(p, i * 500.0) for i, p in enumerate(melody)]
    reference += [_note(p, 4000.0, 1500.0) for p in chord]
    reference += [_note(p, 6000.0 + i * 500.0) for i, p in enumerate(melody)]
    practice = [_note(p, i * 500.0) for i, p in enumerate(melody)]
    practice += [_note(p, 4000.0 + 170.0 * k) for k, p in enumerate(chord)]
    practice += [_note(p, 6000.0 + i * 500.0) for i, p in enumerate(melody)]
    pairs = ChordSequenceAligner().fine_align(practice, reference)
    assert sorted(practice[a].pitch for a, b in pairs if reference[b].onset == 4000.0) == chord
    assert all(practice[a].pitch == reference[b].pitch for a, b in pairs)


def test_roll_rescue_ignores_wrong_pitches_distant_notes_and_unplayed_chords():
    reference = [_note(p, 0.0) for p in (36, 43, 52)] + [_note(p, 9000.0) for p in (40, 47)]
    chords = [NoteChord(frozenset({36, 43, 52}), 0.0, (0, 1, 2)), NoteChord(frozenset({40, 47}), 9000.0, (3, 4))]
    # 43 follows within reach; 53 is a wrong pitch; 52 comes too late; nothing
    # of the second chord was matched, so its notes are not guessed at.
    practice = [_note(36, 0.0), _note(43, 250.0), _note(53, 400.0), _note(52, 900.0), _note(40, 1000.0)]
    assert rescue_rolled_notes(chords, reference, practice, [(0, 0)]) == [(1, 1)]


def test_accuracy_counts_right_notes_whatever_their_timing():
    rng = random.Random(1)
    reference = [_note(60 + i % 12, t) for i, t in enumerate(STEADY)]
    practice = [_note(60 + i % 12, 500.0 + t + rng.uniform(-60, 60)) for i, t in enumerate(STEADY)]
    analyzer = PerformanceAnalyzer()
    aligned = analyzer.calculate_note_metrics(practice, reference, [(i, i) for i in range(60)])
    stats = analyzer.aggregate_performance_stats(aligned, reference_notes=reference)
    assert stats.accuracy_percent == 100.0
    assert stats.execution_score_percent < 95.0


def test_practice_date_prefers_the_filename_over_the_file_mtime():
    mtime = 1798465466819.0  # 2026-12-28: reset by a git checkout
    assert infer_performed_at("20260704_practice.mid", mtime).date().isoformat() == "2026-07-04"
    assert infer_performed_at("practice.mid", mtime).date().isoformat() == "2026-12-28"

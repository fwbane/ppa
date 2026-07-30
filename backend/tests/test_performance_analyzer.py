from __future__ import annotations

import pytest

from app.schemas.note import NoteEvent
from app.services.metrics import (
    build_reference_clusters,
    compute_dynamic_jerkiness,
    compute_error_cost,
    compute_expected_start_times,
    compute_tempo_evenness,
    compute_tempo_ratios_for_pairs,
)
from app.services.performance_analyzer import PerformanceAnalyzer


def _note(note_id: str, pitch: int, onset: float, duration: float = 200.0, velocity: int = 90) -> NoteEvent:
    return NoteEvent(note_id=note_id, pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def test_metric_primitives_are_deterministic():
    reference_notes = [
        _note("r1", 60, 0.0, velocity=70),
        _note("r2", 64, 30.0, velocity=80),
        _note("r3", 67, 300.0, velocity=90),
    ]
    practice_notes = [
        _note("p1", 60, 10.0, velocity=60),
        _note("p2", 64, 46.0, velocity=75),
        _note("p3", 67, 360.0, velocity=95),
    ]
    pairs = [(0, 0), (1, 1), (2, 2)]

    clusters = build_reference_clusters(reference_notes, cluster_window_ms=50.0)
    assert clusters == {0: 1, 1: 1, 2: None}

    ratios = compute_tempo_ratios_for_pairs(pairs, practice_notes, reference_notes, lookback_notes=10)
    assert ratios == pytest.approx([1.2, 1.2, 1.162962962962963], abs=1e-9)

    expected = compute_expected_start_times(pairs, practice_notes, reference_notes, ratios)
    assert expected[0] == pytest.approx(10.0)
    assert expected[1] == pytest.approx(46.0)
    assert expected[2] == pytest.approx(370.0)

    jerk = compute_dynamic_jerkiness(pairs, practice_notes)
    assert jerk[0] == pytest.approx(0.0)
    assert jerk[1] == pytest.approx(abs(95 - 2 * 75 + 60) / 127.0)
    assert jerk[2] == pytest.approx(0.0)

    evenness = compute_tempo_evenness(ratios)
    assert evenness == pytest.approx([1.0, 1.0, 1.0 / (1.0 + 0.03703703703703698)], abs=1e-9)

    error_cost = compute_error_cost(
        signed_timing_error=20.0,
        pitch_mismatch_error=2.0,
        duration_error=10.0,
        reference_duration=200.0,
        dynamic_jerkiness=0.4,
        tempo_evenness=0.8,
    )
    assert error_cost == pytest.approx(0.195, abs=1e-9)


def test_cluster_detection_regression_around_50ms_boundary():
    reference_notes = [
        _note("r1", 60, 0.0),
        _note("r2", 64, 49.999),
        _note("r3", 67, 50.0),
        _note("r4", 69, 99.999),
    ]

    clusters = build_reference_clusters(reference_notes, cluster_window_ms=50.0)
    # Strictly less-than 50ms means [0.0, 49.999] cluster, [50.0, 99.999] cluster.
    assert clusters == {0: 1, 1: 1, 2: 2, 3: 2}


def test_build_reference_clusters_default_window_does_not_merge_a_trill():
    # Real onsets from a reference score: a genuine two-note chord (r1/r2, same
    # onset) followed by a fast trill alternating pitch 75/74 every ~35.5ms.
    # With the old 50ms default, consecutive trill notes were spuriously
    # merged into "chords" despite each one's duration ending exactly as the
    # next begins (zero overlap -- sequential, not simultaneous).
    reference_notes = [
        _note("r1", 46, 129579.813, duration=638.298),
        _note("r2", 65, 129579.813, duration=638.298),
        _note("trill1", 75, 129650.735, duration=35.461),
        _note("trill2", 74, 129686.196, duration=35.461),
        _note("trill3", 75, 129721.657, duration=35.461),
    ]

    clusters = build_reference_clusters(reference_notes)

    assert clusters[0] == clusters[1] is not None  # the real chord still clusters
    assert clusters[2] is None  # each trill note stands alone
    assert clusters[3] is None
    assert clusters[4] is None


@pytest.mark.parametrize("tempo_scale", [0.5, 0.75, 1.0, 1.5, 2.0])
def test_uniform_tempo_scaling_is_metric_stable(tempo_scale: float):
    reference_notes = [_note(f"r{idx}", 60 + idx, onset=idx * 200.0, duration=160.0) for idx in range(12)]
    practice_notes = [
        _note(
            f"p{idx}",
            60 + idx,
            onset=1000.0 + (idx * 200.0 * tempo_scale),
            duration=160.0 * tempo_scale,
            velocity=90,
        )
        for idx in range(12)
    ]
    mapping = [(idx, idx) for idx in range(12)]

    analyzer = PerformanceAnalyzer()
    aligned = analyzer.calculate_note_metrics(practice_notes, reference_notes, mapping)
    assert len(aligned) == 12

    max_abs_timing = max(abs(note.signed_timing_error or 0.0) for note in aligned)
    assert max_abs_timing <= 1e-6
    assert max((note.error_cost or 0.0) for note in aligned) <= 0.02
    # A uniform tempo ratio should remain even across the sequence.
    assert min((note.tempo_evenness or 0.0) for note in aligned[1:]) >= 0.999


def test_performance_analyzer_outputs_required_fields_and_aggregate_stats():
    reference_notes = [
        _note("r1", 60, 0.0, duration=200.0, velocity=72),
        # 5ms apart: a genuine chord under PerformanceAnalyzer's tight
        # chord_cluster_window_ms (15ms) -- see build_reference_clusters.
        _note("r2", 64, 5.0, duration=200.0, velocity=78),
        _note("r3", 67, 300.0, duration=180.0, velocity=81),
    ]
    practice_notes = [
        _note("p1", 60, 3.0, duration=210.0, velocity=70),
        _note("p2", 63, 17.0, duration=180.0, velocity=88),
        _note("p3", 67, 315.0, duration=190.0, velocity=95),
    ]
    mapping = [(0, 0), (1, 1), (2, 2)]

    analyzer = PerformanceAnalyzer()
    aligned = analyzer.calculate_note_metrics(practice_notes, reference_notes, mapping)
    first = aligned[0]

    assert first.ref_note_index == 0
    assert first.expected_start_time is not None
    assert first.cluster_id == 1
    assert first.signed_timing_error is not None
    assert first.pitch_mismatch_error is not None
    assert first.duration_error is not None
    assert first.dynamic_jerkiness is not None
    assert first.tempo_evenness is not None
    assert first.error_cost is not None

    aggregate = analyzer.aggregate_performance_stats(aligned)
    assert aggregate.note_count == 3.0
    assert 0.0 <= aggregate.accuracy_percent <= 100.0
    assert aggregate.alignment_cost >= 0.0
    assert aggregate.average_error_cost == aggregate.alignment_cost
    assert 0.0 <= aggregate.avg_togetherness <= 1.0

    aggregate_with_counts = analyzer.aggregate_performance_stats(aligned, reference_notes=reference_notes)
    assert aggregate_with_counts.matched_count + aggregate_with_counts.wrong_pitch_count == 3
    assert aggregate_with_counts.missed_count == 0
    assert aggregate_with_counts.extra_count == 0
    assert aggregate_with_counts.timing_error_stats.mean is not None


def test_expected_starts_use_previous_measure_tempo_ratio():
    reference_notes = [
        _note("r1", 60, 0.0),
        _note("r2", 62, 500.0),
        _note("r3", 64, 1000.0),
        _note("r4", 65, 1500.0),
    ]
    practice_notes = [
        _note("p1", 60, 100.0),
        _note("p2", 62, 700.0),
        _note("p3", 64, 1300.0),
        _note("p4", 65, 1910.0),
    ]
    pairs = [(0, 0), (1, 1), (2, 2), (3, 3)]
    ratios = [1.0, 1.0, 1.0, 1.0]

    expected = compute_expected_start_times(
        pairs,
        practice_notes,
        reference_notes,
        ratios,
        reference_timing_metadata={"measure_starts_ms": [0.0, 1000.0, 2000.0]},
    )
    # measure-1 ratio comes from previous measure starts: (1300-100) / (1000-0) = 1.2
    assert expected[3] == pytest.approx(1900.0)


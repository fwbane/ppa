from __future__ import annotations

import pytest

from app.schemas.note import AlignedNote, NoteEvent
from app.services.metrics import (
    build_reference_clusters,
    compute_dynamic_jerkiness,
    compute_error_cost,
    compute_expected_start_times,
    TEMPO_EVENNESS_GAIN,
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
    # Each pair is its own onset group. Pair 2's ratio is the median of its
    # slopes to groups 0 and 1: median(350 / 300, 314 / 270).
    pair2_ratio = (350.0 / 300.0 + 314.0 / 270.0) / 2.0
    assert ratios == pytest.approx([1.2, 1.2, pair2_ratio], abs=1e-9)

    expected = compute_expected_start_times(pairs, practice_notes, reference_notes, ratios)
    assert expected[0] == pytest.approx(10.0)
    assert expected[1] == pytest.approx(46.0)
    assert expected[2] == pytest.approx(370.0)

    jerk = compute_dynamic_jerkiness(pairs, practice_notes)
    assert jerk[0] == pytest.approx(0.0)
    assert jerk[1] == pytest.approx(abs(95 - 2 * 75 + 60) / 127.0)
    assert jerk[2] == pytest.approx(0.0)

    evenness = compute_tempo_evenness(ratios)
    assert evenness == pytest.approx([1.0, 1.0, 1.0 / (1.0 + TEMPO_EVENNESS_GAIN * (1.2 - pair2_ratio))], abs=1e-9)

    error_cost = compute_error_cost(
        signed_timing_error=20.0,
        pitch_mismatch_error=2.0,
        duration_error=10.0,
        reference_duration=200.0,
        dynamic_jerkiness=0.4,
        tempo_evenness=0.8,
    )
    assert error_cost == pytest.approx(0.195, abs=1e-9)



def _steady_passage(count: int, ref_step: float, speed: float, start: float = 1000.0):
    """Monophonic passage: reference every ``ref_step`` ms, practice at ``speed``x
    the reference duration (ratio = practice_delta / ref_delta)."""
    reference = [_note(f"r{i}", 60 + (i % 12), i * ref_step) for i in range(count)]
    practice = [_note(f"p{i}", 60 + (i % 12), start + i * ref_step * speed) for i in range(count)]
    pairs = [(i, i) for i in range(count)]
    return reference, practice, pairs


def test_tempo_ratio_steady_performance_is_constant():
    reference, practice, pairs = _steady_passage(count=40, ref_step=250.0, speed=0.8)

    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference, lookback_notes=10)

    assert ratios == pytest.approx([0.8] * 40, abs=1e-9)


def _rolled_chord_passage(roll_ms: float):
    """Steady 1.0x passage of 250 ms notes with one 4-note chord at reference
    onset 5000 ms, rolled in performance: chord note ``k`` is ``k * roll_ms``
    after the beat. Returns the ratios and the chord's pair indices."""
    reference: list[NoteEvent] = []
    practice: list[NoteEvent] = []
    for i in range(40):
        onset = i * 250.0
        if i == 20:
            for k, pitch in enumerate((48, 52, 55, 60)):
                reference.append(_note(f"r{i}_{k}", pitch, onset))
                practice.append(_note(f"p{i}_{k}", pitch, onset + roll_ms * k))
        else:
            reference.append(_note(f"r{i}", 62, onset))
            practice.append(_note(f"p{i}", 62, onset))
    pairs = [(i, i) for i in range(len(reference))]
    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference, lookback_notes=10)
    return ratios, range(20, 24)


@pytest.mark.parametrize(("roll_ms", "bound"), [(20.0, 0.05), (30.0, 0.05), (50.0, 0.06)])
def test_tempo_ratio_rolled_chord_moves_only_its_own_group(roll_ms, bound):
    # The chord is one onset group whose practice onset is the median of its
    # notes (1.5 * roll_ms late), so only the chord group's ratio moves. At
    # 50 ms per note the chord really is 75 ms late, hence the 6% bound.
    ratios, chord = _rolled_chord_passage(roll_ms)

    chord_ratios = [ratios[i] for i in chord]
    assert len(set(chord_ratios)) == 1
    assert abs(chord_ratios[0] - 1.0) < bound
    assert chord_ratios[0] > 1.0
    others = [r for i, r in enumerate(ratios) if i not in chord]
    assert others == pytest.approx([1.0] * len(others), abs=1e-9)


def test_tempo_ratio_late_note_does_not_echo_into_later_groups():
    # One note 40 ms late in a steady 1.0x passage. It moves the ratio at its
    # own group; later it is one outlying anchor among ten, which the median
    # ignores, so the ratio does not move a second time.
    reference, practice, pairs = _steady_passage(count=40, ref_step=250.0, speed=1.0)
    late = 20
    practice[late] = _note(f"p{late}", practice[late].pitch, practice[late].onset + 40.0)

    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference, lookback_notes=10)

    assert ratios[late] > 1.0 + 1e-3
    assert ratios[:late] == pytest.approx([1.0] * late, abs=1e-9)
    assert max(abs(r - 1.0) for r in ratios[late + 1 :]) < 0.01


def test_tempo_ratio_real_tempo_change_shows_within_lookback_window():
    lookback = 10
    ref_step = 250.0
    change_at = 20
    reference = [_note(f"r{i}", 60, i * ref_step) for i in range(50)]
    practice: list[NoteEvent] = []
    onset = 0.0
    for i in range(50):
        practice.append(_note(f"p{i}", 60, onset))
        # 1.0x up to note ``change_at``, then 1.5x (slower) from there on.
        onset += ref_step * (1.0 if i < change_at else 1.5)
    pairs = [(i, i) for i in range(50)]

    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference, lookback_notes=lookback)

    assert ratios[: change_at + 1] == pytest.approx([1.0] * (change_at + 1), abs=1e-9)
    # The ratio rises while the window straddles the change...
    window = ratios[change_at : change_at + lookback + 1]
    assert all(b >= a for a, b in zip(window, window[1:]))
    assert window[-1] > window[0]
    # ...and is within 2% of the new tempo by the end of the window.
    assert ratios[change_at + lookback] == pytest.approx(1.5, rel=0.02)
    assert ratios[change_at + lookback :] == pytest.approx([1.5] * (50 - change_at - lookback), rel=0.02)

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
    # Register-aware default: the first note has no earlier neighbour, so it is
    # unmeasured (None), not scored as perfectly smooth.
    assert first.dynamic_jerkiness is None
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



# --- Coverage / accuracy / extra notes (critique fix plan, Task 2.1) ---------

_SCALE_LEN = 8
_TAKE_START_MS = 1000.0
_STEP_MS = 250.0


def _scale_reference() -> list[NoteEvent]:
    return [_note(f"r{idx}", 60 + idx, onset=idx * _STEP_MS) for idx in range(_SCALE_LEN)]


def _played(ref_indices: list[int]) -> list[NoteEvent]:
    """Practice notes playing exactly the given reference notes, in time."""
    return [_note(f"p{idx}", 60 + idx, onset=_TAKE_START_MS + idx * _STEP_MS) for idx in ref_indices]


def _segment_bounds() -> tuple[float, float]:
    return _TAKE_START_MS, _TAKE_START_MS + (_SCALE_LEN - 1) * _STEP_MS + 200.0


def _analyze(practice_notes, reference_notes, mapping):
    analyzer = PerformanceAnalyzer()
    start, end = _segment_bounds()
    aligned = analyzer.calculate_note_metrics(
        practice_notes, reference_notes, mapping, segment_start=start, segment_end=end
    )
    return aligned, analyzer.aggregate_performance_stats(aligned, reference_notes=reference_notes)


def test_perfect_take_has_full_coverage_and_accuracy():
    reference_notes = _scale_reference()
    played = list(range(_SCALE_LEN))
    aligned, stats = _analyze(_played(played), reference_notes, [(i, i) for i in played])

    assert len(aligned) == _SCALE_LEN
    assert stats.reference_note_count == _SCALE_LEN
    assert stats.attempted_reference_note_count == _SCALE_LEN
    assert stats.coverage_percent == pytest.approx(100.0)
    assert stats.missed_count == 0
    assert stats.unplayed_count == 0
    assert stats.extra_count == 0
    assert stats.accuracy_percent == pytest.approx(100.0, abs=0.5)
    # With nothing missed or extra, accuracy is exactly the execution score.
    assert stats.accuracy_percent == pytest.approx(stats.execution_score_percent, abs=1e-3)


def test_take_that_stops_halfway_loses_coverage_not_accuracy():
    reference_notes = _scale_reference()
    played = list(range(_SCALE_LEN // 2))
    _, stats = _analyze(_played(played), reference_notes, [(i, i) for i in played])

    assert stats.coverage_percent == pytest.approx(50.0)
    assert stats.attempted_reference_note_count == _SCALE_LEN // 2
    assert stats.unplayed_count == _SCALE_LEN // 2
    assert stats.missed_count == 0
    assert stats.accuracy_percent == pytest.approx(100.0, abs=0.5)
    assert stats.accuracy_percent == pytest.approx(stats.execution_score_percent, abs=1e-3)


def test_take_with_skipped_middle_notes_loses_accuracy():
    reference_notes = _scale_reference()
    # Skips reference notes 2 and 3. (Not 3 and 4: note 4 opens the second
    # measure, and compute_expected_start_times anchors each measure on its
    # first played note, so skipping it would add timing error to the
    # matched notes too -- that formula is out of scope here.)
    played = [0, 1, 4, 5, 6, 7]
    practice_notes = _played(played)
    _, stats = _analyze(practice_notes, reference_notes, [(pos, ref) for pos, ref in enumerate(played)])

    assert stats.coverage_percent == pytest.approx(100.0)
    assert stats.missed_count == 2
    assert stats.unplayed_count == 0
    # Matched notes are near-perfect, so the 2 missed of 8 attempted dominate.
    assert stats.execution_score_percent > 95.0
    assert stats.accuracy_percent == pytest.approx(75.0, abs=1.0)


def test_take_with_extra_notes_loses_accuracy_and_persists_extras(monkeypatch):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from app.db.models import Base, PerformanceNote, PracticeSession, ReferencePiece, Segment
    from app.schemas.note import SegmentBoundary
    from app.services import practice_ingestion_service

    reference_notes = _scale_reference()
    played = list(range(_SCALE_LEN))
    practice_notes = _played(played) + [
        _note("x1", 90, onset=_TAKE_START_MS + 125.0),
        _note("x2", 91, onset=_TAKE_START_MS + 375.0),
        _note("outside", 92, onset=9000.0),  # outside the segment: not an extra
    ]
    mapping = [(i, i) for i in played]

    aligned, stats = _analyze(practice_notes, reference_notes, mapping)
    extras = [note for note in aligned if note.ref_note_index is None]
    assert sorted(note.note_id for note in extras) == ["x1", "x2"]
    for note in extras:
        assert note.error_cost is None
        assert note.signed_timing_error is None
        assert note.expected_start_time is None
        assert note.cluster_id is None
    assert stats.note_count == 10.0
    assert stats.extra_count == 2
    assert stats.missed_count == 0
    assert stats.execution_score_percent > 99.0
    # 8 near-perfect matched notes over (8 attempted + 2 extra).
    assert stats.accuracy_percent == pytest.approx(80.0, abs=1.0)
    # Extras carry no metrics, so they leave the metric bundles untouched.
    assert stats.timing_error_stats.max == pytest.approx(0.0, abs=1e-6)

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            reference = ReferencePiece(
                title="Scale", composer="Test", file_sha256="c" * 64, coarse_seed_signature=[60, 61, 62]
            )
            practice = PracticeSession(filename="take.mid", duration_ms=10_000.0)
            db.add_all([reference, practice])
            db.flush()
            start, end = _segment_bounds()
            segment = Segment(
                practice_id=practice.id,
                reference_id=reference.id,
                start_time=start,
                end_time=end,
                confidence_score=1.0,
            )
            db.add(segment)
            db.flush()

            monkeypatch.setattr(
                practice_ingestion_service.segmentation_service,
                "align_segment_notes",
                lambda **_kwargs: mapping,
            )
            practice_ingestion_service.recompute_and_persist_performance_notes(
                db=db,
                segment=segment,
                practice_notes=practice_notes,
                boundary=SegmentBoundary(
                    reference_id=reference.id, start_time=start, end_time=end, confidence_score=1.0
                ),
                reference_notes=reference_notes,
            )
            db.flush()

            rows = db.scalars(select(PerformanceNote).where(PerformanceNote.segment_id == segment.id)).all()
            assert len(rows) == 10
            extra_rows = [row for row in rows if row.mapped_ref_note_index is None]
            assert sorted(row.pitch for row in extra_rows) == [90, 91]
            for row in extra_rows:
                assert row.error_cost is None
                assert row.signed_timing_error is None
                assert row.pitch_mismatch_error is None
                assert row.duration_error is None
                assert row.dynamic_jerkiness is None
                assert row.tempo_evenness is None
                assert row.tempo_ratio_delta is None
            assert segment.aggregate_stats["extra_count"] == 2
            assert segment.aggregate_stats["accuracy_percent"] == pytest.approx(80.0, abs=1.0)

            # Pooled practice stats: counts sum and accuracy comes from the
            # segment, not from the matched-only mean.
            practice_ingestion_service.recompute_practice_aggregate_stats(db=db, practice=practice)
            assert practice.aggregate_stats["extra_count"] == 2
            assert practice.aggregate_stats["accuracy_percent"] == pytest.approx(
                segment.aggregate_stats["accuracy_percent"]
            )
            assert practice.aggregate_stats["execution_score_percent"] > 99.0
    finally:
        engine.dispose()


def test_pooled_accuracy_and_coverage_are_weighted_by_segment_size():
    from app.schemas.note import AggregateStats

    analyzer = PerformanceAnalyzer()
    small = AggregateStats(
        accuracy_percent=50.0,
        coverage_percent=100.0,
        reference_note_count=4,
        attempted_reference_note_count=4,
        extra_count=0,
        missed_count=2,
    )
    large = AggregateStats(
        accuracy_percent=100.0,
        coverage_percent=50.0,
        reference_note_count=12,
        attempted_reference_note_count=6,
        extra_count=6,
        unplayed_count=6,
    )
    aligned = [
        AlignedNote(note_id="a", pitch=60, onset=0.0, duration=100.0, velocity=80, ref_note_index=0, error_cost=0.1)
    ]

    pooled = analyzer.aggregate_performance_stats(aligned, segment_stats=[small, large])

    # accuracy weights 4 vs 12 (attempted + extra); coverage weights 4 vs 12 (reference notes)
    assert pooled.accuracy_percent == pytest.approx((50.0 * 4 + 100.0 * 12) / 16)
    assert pooled.coverage_percent == pytest.approx((100.0 * 4 + 50.0 * 12) / 16)
    assert pooled.extra_count == 6
    assert pooled.missed_count == 2
    assert pooled.unplayed_count == 6
    assert pooled.reference_note_count == 16
    assert pooled.attempted_reference_note_count == 10
    assert pooled.execution_score_percent == pytest.approx(90.0)


def test_dynamic_jerkiness_explicit_none_matches_default():
    practice = [
        _note(f"p{i}", 48 + (i * 7) % 30, i * 100.0, velocity=40 + (i * 37) % 80)
        for i in range(30)
    ]
    pairs = [(i, i) for i in range(30)]

    default = compute_dynamic_jerkiness(pairs, practice)
    explicit = compute_dynamic_jerkiness(pairs, practice, max_pitch_distance=None)

    assert explicit == default
    for idx in range(1, 29):
        velocities = (practice[idx - 1].velocity, practice[idx].velocity, practice[idx + 1].velocity)
        assert default[idx] == abs(velocities[2] - 2 * velocities[1] + velocities[0]) / 127.0
    assert default[0] == 0.0 and default[29] == 0.0


def _alternating_hands(count: int):
    """Melody (high, velocity 90) alternating with accompaniment (low, velocity 40)."""
    practice = []
    for i in range(count):
        if i % 2 == 0:
            practice.append(_note(f"p{i}", 72 + (i // 2) % 5, i * 100.0, velocity=90))
        else:
            practice.append(_note(f"p{i}", 48 + (i // 2) % 5, i * 100.0, velocity=40))
    return practice, [(i, i) for i in range(count)]


def test_dynamic_jerkiness_register_aware_ignores_alternating_hands():
    practice, pairs = _alternating_hands(40)

    adjacent = compute_dynamic_jerkiness(pairs, practice)
    register = compute_dynamic_jerkiness(pairs, practice, reference_notes=practice, max_pitch_distance=7)

    # Adjacent neighbours compare melody with accompaniment: |40 - 180 + 40| / 127.
    assert adjacent[10] == pytest.approx(100.0 / 127.0)
    assert sum(adjacent.values()) / len(adjacent) > 0.7
    # The first and last note of each hand have no neighbour on one side (None).
    assert [idx for idx, value in register.items() if value is None] == [0, 1, 38, 39]
    assert max(value for value in register.values() if value is not None) == pytest.approx(0.0)


def test_dynamic_jerkiness_register_aware_detects_spike_within_register():
    practice, pairs = _alternating_hands(40)
    spike_idx = 20  # a melody note
    practice[spike_idx] = _note("spike", practice[spike_idx].pitch, practice[spike_idx].onset, velocity=127)

    register = compute_dynamic_jerkiness(pairs, practice, reference_notes=practice, max_pitch_distance=7)

    # Spike compared with its melody neighbours: |90 - 254 + 90| / 127.
    assert register[spike_idx] == pytest.approx(74.0 / 127.0)
    # Neighbouring melody notes see it too; accompaniment does not.
    assert register[spike_idx - 2] == pytest.approx(37.0 / 127.0)
    assert register[spike_idx + 2] == pytest.approx(37.0 / 127.0)
    assert register[spike_idx - 1] == pytest.approx(0.0)
    assert register[spike_idx + 1] == pytest.approx(0.0)


def test_dynamic_jerkiness_register_aware_window_and_missing_neighbours():
    # A lone high note among low notes has no in-register neighbour within the window.
    practice = [_note(f"p{i}", 48, i * 100.0, velocity=60) for i in range(5)]
    practice[2] = _note("high", 84, 200.0, velocity=100)
    pairs = [(i, i) for i in range(5)]

    register = compute_dynamic_jerkiness(pairs, practice, reference_notes=practice, max_pitch_distance=7)
    assert register[2] is None
    # Low note 1 skips the high note and uses note 3 as its next neighbour.
    assert register[1] == pytest.approx(0.0)

    # With a window of 1 the skip is not allowed, so note 1 has no next neighbour.
    practice[3] = _note("p3", 48, 300.0, velocity=20)
    assert compute_dynamic_jerkiness(
        pairs, practice, reference_notes=practice, max_pitch_distance=7
    )[1] == pytest.approx(40.0 / 127.0)
    assert compute_dynamic_jerkiness(
        pairs, practice, reference_notes=practice, max_pitch_distance=7, neighbour_window=1
    )[1] is None


def test_dynamic_jerkiness_register_aware_requires_reference_notes():
    practice, pairs = _alternating_hands(6)
    with pytest.raises(ValueError):
        compute_dynamic_jerkiness(pairs, practice, max_pitch_distance=7)


def _block_chords(velocities: list[tuple[int, int, int]]):
    """Three-note chords (C-E-G) every 500 ms; reference and practice share onsets."""
    reference, practice, pairs = [], [], []
    for chord, chord_velocities in enumerate(velocities):
        for voice, (pitch, velocity) in enumerate(zip((60, 64, 67), chord_velocities)):
            idx = len(reference)
            reference.append(_note(f"r{idx}", pitch, chord * 500.0))
            practice.append(_note(f"p{idx}", pitch, chord * 500.0 + voice, velocity=velocity))
            pairs.append((idx, idx))
    return reference, practice, pairs


def test_dynamic_jerkiness_register_aware_never_uses_chord_mates():
    # A steady crescendo, chord by chord. Comparing with a chord mate (same
    # velocity) on one side and the neighbouring chord on the other would read
    # it as uneven: |60 - 120 + 50| / 127 for chord 1's first voice.
    reference, practice, pairs = _block_chords([(v, v, v) for v in (50, 60, 70, 80, 90)])

    register = compute_dynamic_jerkiness(pairs, practice, reference_notes=reference, max_pitch_distance=7)

    # Chord 0 and chord 4 have no earlier / later chord: not measured.
    assert all(register[idx] is None for idx in (0, 1, 2, 12, 13, 14))
    # Middle chords compare with the neighbouring chords, never with their own voices.
    assert all(register[idx] == pytest.approx(0.0) for idx in range(3, 12))

    # Order within the chord does not matter: reversing the voices gives the same values.
    reversed_pairs = []
    for chord in range(5):
        reversed_pairs += [pairs[chord * 3 + voice] for voice in (2, 1, 0)]
    assert compute_dynamic_jerkiness(
        reversed_pairs, practice, reference_notes=reference, max_pitch_distance=7
    ) == register


def test_dynamic_jerkiness_register_aware_uses_nearest_earlier_and_later_chord():
    reference, practice, pairs = _block_chords([(60, 60, 60), (60, 60, 60), (60, 100, 60), (60, 60, 60)])

    register = compute_dynamic_jerkiness(pairs, practice, reference_notes=reference, max_pitch_distance=7)

    # Chord 1, middle voice (64): previous neighbour is the nearest earlier
    # in-range pair (chord 0's G, 67), next is chord 2's C (60) -- both 60.
    assert register[4] == pytest.approx(0.0)
    # Chord 2, middle voice spikes: neighbours are chord 1's G and chord 3's C.
    assert register[7] == pytest.approx(80.0 / 127.0)
    # Chord 2's other voices are not compared with the spiking mate.
    assert register[6] == pytest.approx(0.0)
    assert register[8] == pytest.approx(0.0)
    # Chord 1's G (67) sees chord 2's C (60) as its next neighbour, not the spike.
    assert register[5] == pytest.approx(0.0)


def test_dynamic_jerkiness_register_aware_default_window_is_16():
    # Low notes at 0, 16 and 17; fifteen high notes in between.
    practice = [_note("p0", 48, 0.0, velocity=60)]
    practice += [_note(f"p{i}", 84, i * 100.0, velocity=60) for i in range(1, 16)]
    practice += [_note("p16", 48, 1600.0, velocity=60), _note("p17", 48, 1700.0, velocity=60)]
    pairs = [(i, i) for i in range(len(practice))]

    register = compute_dynamic_jerkiness(pairs, practice, reference_notes=practice, max_pitch_distance=7)
    # Note 16 reaches back 16 pairs to note 0.
    assert register[16] == pytest.approx(0.0)
    narrow = compute_dynamic_jerkiness(
        pairs, practice, reference_notes=practice, max_pitch_distance=7, neighbour_window=8
    )
    assert narrow[16] is None


def test_error_cost_counts_missing_jerkiness_as_zero_at_usual_weight():
    kwargs = dict(
        signed_timing_error=20.0,
        pitch_mismatch_error=2.0,
        duration_error=10.0,
        reference_duration=200.0,
        tempo_evenness=0.8,
    )
    with_zero = compute_error_cost(dynamic_jerkiness=0.0, **kwargs)
    missing = compute_error_cost(dynamic_jerkiness=None, **kwargs)
    assert missing == pytest.approx(with_zero)
    assert compute_error_cost(
        signed_timing_error=1000.0,
        pitch_mismatch_error=24.0,
        duration_error=1000.0,
        reference_duration=200.0,
        dynamic_jerkiness=None,
        tempo_evenness=0.0,
    ) == pytest.approx(0.85)


def test_unmeasured_jerkiness_is_none_and_left_out_of_segment_mean(monkeypatch):
    import functools

    from app.services import performance_analyzer as analyzer_module

    # Force register-aware mode in the analyzer, whatever the default is.
    monkeypatch.setattr(
        analyzer_module,
        "compute_dynamic_jerkiness",
        functools.partial(compute_dynamic_jerkiness, max_pitch_distance=7),
    )
    # Low line with a lone high note (index 3) that has no in-register neighbour.
    pitches = [48, 50, 52, 84, 53, 52, 50, 48]
    velocities = [60, 70, 60, 100, 60, 70, 60, 70]
    reference = [_note(f"r{i}", pitch, i * 250.0) for i, pitch in enumerate(pitches)]
    practice = [
        _note(f"p{i}", pitch, 1000.0 + i * 250.0, velocity=velocity)
        for i, (pitch, velocity) in enumerate(zip(pitches, velocities))
    ]
    analyzer = PerformanceAnalyzer()
    aligned = analyzer.calculate_note_metrics(practice, reference, [(i, i) for i in range(len(pitches))])

    by_id = {note.note_id: note for note in aligned}
    assert by_id["p0"].dynamic_jerkiness is None
    assert by_id["p3"].dynamic_jerkiness is None
    assert by_id["p7"].dynamic_jerkiness is None
    assert by_id["p3"].error_cost is not None and 0.0 <= by_id["p3"].error_cost <= 1.0
    measured = [note.dynamic_jerkiness for note in aligned if note.dynamic_jerkiness is not None]
    assert len(measured) == 5
    assert all(value > 0.0 for value in measured)

    stats = analyzer.aggregate_performance_stats(aligned)
    assert stats.avg_dynamic_jerkiness == pytest.approx(sum(measured) / len(measured), abs=1e-6)
    assert stats.jerkiness_stats.min == pytest.approx(min(measured), abs=1e-6)


def test_performance_detail_reference_note_jerkiness_skips_unmeasured():
    from types import SimpleNamespace

    from app.api.routes.practices import _build_performance_detail_response
    from app.schemas.note import AggregateStats

    reference = SimpleNamespace(
        title="Piece",
        notes=[
            SimpleNamespace(id=f"r{i}", pitch=60, onset=i * 100.0, duration=100.0, velocity=64, note_index=i, cluster_id=None)
            for i in range(3)
        ]
    )

    def performed(note_id: str, ref_idx: int, jerkiness: float | None) -> AlignedNote:
        return AlignedNote(
            note_id=note_id, pitch=60, onset=ref_idx * 100.0, duration=100.0, velocity=64,
            ref_note_index=ref_idx, signed_timing_error=0.0, pitch_mismatch_error=0.0,
            dynamic_jerkiness=jerkiness, error_cost=0.1,
        )

    response = _build_performance_detail_response(
        practice_id="p",
        reference_id="r",
        reference=reference,
        practice=SimpleNamespace(filename="practice.mid"),
        performance_notes=[
            performed("a", 0, 0.2),
            performed("b", 0, None),
            performed("c", 1, None),
            performed("d", 2, 0.4),
            performed("e", 2, 0.2),
        ],
        precomputed_stats=AggregateStats(),
    )
    by_index = {note.ref_note_index: note for note in response.reference_notes}
    assert by_index[0].dynamic_jerkiness == pytest.approx(0.2)
    assert by_index[1].dynamic_jerkiness is None
    assert by_index[2].dynamic_jerkiness == pytest.approx(0.3)

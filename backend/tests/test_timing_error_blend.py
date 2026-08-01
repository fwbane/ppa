"""Candidate timing-error blend: metric self-tests against hand-derived numbers.

Companion to ``timing_error_blend_plan.md`` at the repo root. These tests
exercise ``alignment_eval.blended_timing`` (an experimental comparison
harness, not the production formula in ``app/services/metrics.py`` /
``performance_analyzer.py`` -- neither is touched here) against the 11
synthetic scenarios in the plan, each with an expected value derived
algebraically from the blend formula rather than eyeballed:

    expected_i = w * expected_measure_i + (1 - w) * expected_prev_i
    error_i    = actual_i - expected_i
               = w * error_measure_i + (1 - w) * error_prev_i

Values are computed from named variables (step sizes, glitch magnitudes) in
each test rather than typed as decimal literals, so a transcription slip
shows up as a failing `pytest.approx` comparison instead of silently matching
a wrong hand-typed number.
"""

from __future__ import annotations

import pytest

from alignment_eval.blended_timing import (
    compute_blended_expected_start_times,
    measure_bookkeeping,
    select_previous_note,
)
from app.schemas.note import NoteEvent
from app.services.metrics import build_reference_clusters, compute_expected_start_times, compute_tempo_ratios_for_pairs


def _note(pitch: int, onset: float, duration: float = 200.0, velocity: int = 90) -> NoteEvent:
    return NoteEvent(note_id=f"n-{pitch}-{onset}", pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def _identity_pairs(n: int) -> list[tuple[int, int]]:
    return [(i, i) for i in range(n)]


def _run(
    pairs: list[tuple[int, int]],
    practice: list[NoteEvent],
    reference: list[NoteEvent],
    w: float,
    timing_metadata: dict[str, object] | None = None,
):
    """Compute ratios + measure-anchored + blended results for a fixture."""
    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference)
    blended, measure, prev, w_used = compute_blended_expected_start_times(
        pairs, practice, reference, ratios, w, reference_timing_metadata=timing_metadata
    )
    return ratios, blended, measure, prev, w_used


def _assert_bounded(practice_idx: int, blended: dict, measure: dict, prev: dict, practice: list[NoteEvent]) -> None:
    """Cross-cutting invariant: |blended error| never exceeds the larger of
    the two component errors -- blended_error is a convex combination
    (w, 1-w) of measure_error and prev_error, so this must hold for any
    w in [0, 1]."""
    if practice_idx not in prev:
        return  # w=1 fallback note: blended == measure trivially.
    actual = practice[practice_idx].onset
    measure_err = abs(actual - measure[practice_idx])
    prev_err = abs(actual - prev[practice_idx])
    blended_err = abs(actual - blended[practice_idx])
    assert blended_err <= max(measure_err, prev_err) + 1e-6


def _assert_all_bounded(blended: dict, measure: dict, prev: dict, practice: list[NoteEvent]) -> None:
    for practice_idx in blended:
        _assert_bounded(practice_idx, blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 1: C-major arpeggio, uneven subdivision.
# --------------------------------------------------------------------------


def test_uneven_arpeggio_flags_consistent_subdivision_and_manufactures_downbeat_artifact():
    p = 900.0  # practice cycle length
    r = p  # reference cycle length (matched average tempo, ratio == 1 in steady state)
    num_cycles = 4
    early_e = 0.3 * p - r / 3.0  # E's constant offset from even-thirds
    early_g = 0.58 * p - 2.0 * r / 3.0  # G's constant offset from even-thirds

    reference: list[NoteEvent] = []
    practice: list[NoteEvent] = []
    for m in range(num_cycles):
        reference += [_note(60, m * r), _note(64, m * r + r / 3.0), _note(67, m * r + 2.0 * r / 3.0)]
        practice += [_note(60, m * p), _note(64, m * p + 0.3 * p), _note(67, m * p + 0.58 * p)]

    pairs = _identity_pairs(len(reference))
    measure_starts = {"measure_starts_ms": [m * r for m in range(num_cycles + 1)]}
    w = 0.5
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, measure_starts)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=measure_starts)
    for m in range(1, num_cycles):
        assert ratio_by_measure[m] == pytest.approx(1.0)

    # Skip cycle 0 (measure 0 uses the bootstrap ratio, a different quantity
    # than every other measure's endpoint-based ratio -- see the plan).
    for m in range(1, num_cycles):
        c_idx, e_idx, g_idx = 3 * m, 3 * m + 1, 3 * m + 2

        assert measure[c_idx] - practice[c_idx].onset == pytest.approx(0.0)
        assert practice[e_idx].onset - measure[e_idx] == pytest.approx(early_e)
        assert practice[g_idx].onset - measure[g_idx] == pytest.approx(early_g)

        # C's prev is the previous cycle's G (itself early), so C picks up a
        # real, positive ("late") artifact even though C is perfectly timed.
        assert practice[c_idx].onset - blended[c_idx] == pytest.approx((1 - w) * -early_g)
        # E's prev is C -- the measure anchor itself -- so expected_prev and
        # expected_measure coincide exactly and E's value is independent of w.
        assert practice[e_idx].onset - blended[e_idx] == pytest.approx(early_e)
        for other_w in (0.1, 0.9):
            _, blended_w, _, _, _ = _run(pairs, practice, reference, other_w, measure_starts)
            assert practice[e_idx].onset - blended_w[e_idx] == pytest.approx(early_e)
        # G's prev is E: a real smoothing between the measure and prev errors.
        error_prev_g = practice[g_idx].onset - prev[g_idx]
        expected_blended_g_error = w * early_g + (1 - w) * error_prev_g
        assert practice[g_idx].onset - blended[g_idx] == pytest.approx(expected_blended_g_error)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 2: e g f g x N, F consistently early.
# --------------------------------------------------------------------------


def test_repeated_early_note_manufactures_bounded_successor_artifact_and_recovers():
    step = 300.0
    e_amt = 40.0  # F's constant earliness
    n_groups = 3
    w = 0.5

    # Warmup note in measure 0 so the real content lands cleanly in measure 1
    # (avoids the measure-0 bootstrap ratio -- see fixture policy in the plan).
    reference = [_note(60, 0.0)]
    practice = [_note(60, 0.0)]
    for k in range(n_groups):
        base = step + 4 * step * k
        reference += [_note(64, base), _note(67, base + step), _note(65, base + 2 * step), _note(67, base + 3 * step)]
        practice += [
            _note(64, base),
            _note(67, base + step),
            _note(65, base + 2 * step - e_amt),  # F early
            _note(67, base + 3 * step),
        ]

    pairs = _identity_pairs(len(reference))
    timing_metadata = {"measure_starts_ms": [0.0, step]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, timing_metadata)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    assert ratio_by_measure[1] == pytest.approx(1.0)

    for k in range(n_groups):
        e_idx, g0_idx, f_idx, g1_idx = 1 + 4 * k, 2 + 4 * k, 3 + 4 * k, 4 + 4 * k

        assert practice[e_idx].onset - measure[e_idx] == pytest.approx(0.0)
        assert practice[g0_idx].onset - measure[g0_idx] == pytest.approx(0.0)
        assert practice[f_idx].onset - measure[f_idx] == pytest.approx(-e_amt)
        assert practice[g1_idx].onset - measure[g1_idx] == pytest.approx(0.0)

        # F's own predecessor (g0) was exact, so blending doesn't change F's error.
        assert practice[f_idx].onset - blended[f_idx] == pytest.approx(-e_amt)
        # g1 (right after F) manufactures the bounded (1-w)*e_amt artifact.
        assert practice[g1_idx].onset - blended[g1_idx] == pytest.approx((1 - w) * e_amt)
        # Full recovery two notes after F: the next group's E (or end of list).
        if k + 1 < n_groups:
            next_e_idx = 1 + 4 * (k + 1)
            assert practice[next_e_idx].onset - blended[next_e_idx] == pytest.approx(0.0)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 3: thumb-crossover groups (rushed last note, delayed first note).
# --------------------------------------------------------------------------


def test_thumb_crossover_boundary_errors_stay_distinct_and_can_amplify_under_blend():
    step = 300.0
    e1 = 30.0  # last-of-group rush
    e2 = 60.0  # first-of-next-group delay
    w = 0.5

    group_sizes = [3, 4, 3, 4]
    reference = [_note(60, 0.0)]  # measure-0 warmup
    practice = [_note(60, 0.0)]
    onset = step
    group_start_positions: list[int] = []
    for size in group_sizes:
        group_start_positions.append(len(reference))
        for _ in range(size):
            reference.append(_note(64, onset))
            onset += step

    # All real notes exact by default; apply boundary perturbations after.
    practice += [_note(n.pitch, n.onset) for n in reference[1:]]

    boundary_positions: list[tuple[int, int]] = []
    for i in range(len(group_sizes) - 1):
        last_of_group = group_start_positions[i] + group_sizes[i] - 1
        first_of_next = group_start_positions[i + 1]
        boundary_positions.append((last_of_group, first_of_next))
        practice[last_of_group] = _note(reference[last_of_group].pitch, reference[last_of_group].onset - e1)
        practice[first_of_next] = _note(reference[first_of_next].pitch, reference[first_of_next].onset + e2)

    pairs = _identity_pairs(len(reference))
    timing_metadata = {"measure_starts_ms": [0.0, step]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, timing_metadata)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    assert ratio_by_measure[1] == pytest.approx(1.0)

    for last_of_group, first_of_next in boundary_positions:
        assert practice[last_of_group].onset - measure[last_of_group] == pytest.approx(-e1)
        assert practice[last_of_group].onset - blended[last_of_group] == pytest.approx(-e1)  # own predecessor exact

        assert practice[first_of_next].onset - measure[first_of_next] == pytest.approx(e2)
        # Amplified, not damped: L's earliness stacks with the boundary's own
        # lateness via the previous-anchored term.
        expected_amplified = w * e2 + (1 - w) * (e1 + e2)
        assert practice[first_of_next].onset - blended[first_of_next] == pytest.approx(expected_amplified)

        second_of_next = first_of_next + 1
        if second_of_next < len(reference) and reference[second_of_next].onset < reference[first_of_next].onset + 2 * step:
            assert practice[second_of_next].onset - measure[second_of_next] == pytest.approx(0.0)
            assert practice[second_of_next].onset - blended[second_of_next] == pytest.approx(-(1 - w) * e2)

            third_of_next = second_of_next + 1
            if third_of_next < len(reference) and reference[third_of_next].onset < reference[first_of_next].onset + 3 * step:
                # Only true recovery once a note's *actual* predecessor played on schedule.
                if third_of_next not in [p for p, _ in boundary_positions] and third_of_next not in [
                    fp for _, fp in boundary_positions
                ]:
                    assert practice[third_of_next].onset - measure[third_of_next] == pytest.approx(0.0)
                    assert practice[third_of_next].onset - blended[third_of_next] == pytest.approx(0.0)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 4: isolated one-off glitch, no repetition.
# --------------------------------------------------------------------------


def test_isolated_glitch_stays_bounded_to_one_neighbor_and_recovers():
    step = 300.0
    e_amt = 50.0
    glitch_pos = 5
    w = 0.5

    reference = [_note(60, 0.0)] + [_note(64 + i, step * (i + 1)) for i in range(10)]
    practice = [_note(n.pitch, n.onset) for n in reference]
    practice[glitch_pos] = _note(reference[glitch_pos].pitch, reference[glitch_pos].onset - e_amt)

    pairs = _identity_pairs(len(reference))
    timing_metadata = {"measure_starts_ms": [0.0, step]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, timing_metadata)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    assert ratio_by_measure[1] == pytest.approx(1.0)

    assert practice[glitch_pos].onset - measure[glitch_pos] == pytest.approx(-e_amt)
    assert practice[glitch_pos].onset - blended[glitch_pos] == pytest.approx(-e_amt)

    successor = glitch_pos + 1
    assert practice[successor].onset - measure[successor] == pytest.approx(0.0)
    assert practice[successor].onset - blended[successor] == pytest.approx((1 - w) * e_amt)

    recovered = glitch_pos + 2
    assert practice[recovered].onset - measure[recovered] == pytest.approx(0.0)
    assert practice[recovered].onset - blended[recovered] == pytest.approx(0.0)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 5: smooth within-measure accelerando.
# --------------------------------------------------------------------------


def test_smooth_drift_grows_under_measure_anchor_but_only_damped_not_erased_under_blend():
    step = 300.0
    drift_per_note = 10.0
    n_notes = 6
    w = 0.5

    reference = [_note(60, 0.0)] + [_note(64, step * (i + 1)) for i in range(n_notes)]
    practice = [_note(60, 0.0)] + [_note(64, step * (i + 1) - drift_per_note * i) for i in range(n_notes)]

    pairs = _identity_pairs(len(reference))
    timing_metadata = {"measure_starts_ms": [0.0, step]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, timing_metadata)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    assert ratio_by_measure[1] == pytest.approx(1.0)

    for i in range(n_notes):
        pos = i + 1
        expected_measure_error = -drift_per_note * i
        assert practice[pos].onset - measure[pos] == pytest.approx(expected_measure_error)
        if i == 0:
            continue  # first note of the measure: no growth yet, no prev artifact either
        # error_prev is constant (-drift_per_note) regardless of i -- the
        # previous-anchored term only sees the per-note increment, not the
        # accumulated drift, so blending damps (not erases) the growth.
        expected_blended_error = w * expected_measure_error + (1 - w) * (-drift_per_note)
        assert practice[pos].onset - blended[pos] == pytest.approx(expected_blended_error)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 6: cluster-adjacent prev -- skip past chord-mates, not past unrelated notes.
# --------------------------------------------------------------------------


def test_prev_selection_skips_same_cluster_but_not_unrelated_earlier_notes():
    # Pre-cluster isolated note, then a 3-note roll spanning 9ms (< 15ms from
    # group start), then a normal post-cluster note.
    reference = [_note(55, 0.0), _note(60, 50.0), _note(64, 55.0), _note(67, 59.0), _note(72, 250.0)]
    practice = [_note(n.pitch, n.onset) for n in reference]
    pairs = _identity_pairs(len(reference))

    cluster_by_reference_idx = build_reference_clusters(reference, cluster_window_ms=15.0)
    assert cluster_by_reference_idx == {0: None, 1: 1, 2: 1, 3: 1, 4: None}

    # Last member of the roll must skip its two cluster-mates and land on the
    # genuinely earlier, distinct-cluster note -- not stop at the first one.
    assert select_previous_note(3, pairs, reference, cluster_by_reference_idx) == 0
    # The plain note right after the roll is not itself clustered, so there's
    # no simultaneity concern -- it correctly anchors on the roll's last note.
    assert select_previous_note(4, pairs, reference, cluster_by_reference_idx) == 3


# --------------------------------------------------------------------------
# Test 7: no valid prev within the lookback bound.
# --------------------------------------------------------------------------


def test_no_valid_prev_falls_back_to_measure_anchored():
    # First note of the piece: trivially no earlier position at all.
    reference0 = [_note(60, 0.0), _note(62, 300.0)]
    practice0 = [_note(n.pitch, n.onset) for n in reference0]
    pairs0 = _identity_pairs(len(reference0))
    cluster0 = build_reference_clusters(reference0)
    assert select_previous_note(0, pairs0, reference0, cluster0, lookback_notes=10) is None

    ratios0, blended0, measure0, prev0, w_used0 = _run(pairs0, practice0, reference0, 0.5)
    assert 0 not in prev0
    assert w_used0[0] == pytest.approx(1.0)
    assert blended0[0] == pytest.approx(measure0[0])

    # A cluster larger than the lookback window: even walking back the full
    # bound never reaches outside it, so the last member has no valid prev.
    cluster_size = 15
    reference1 = [_note(60 + i, float(i)) for i in range(cluster_size)]  # 0..14ms, all one cluster
    practice1 = [_note(n.pitch, n.onset) for n in reference1]
    pairs1 = _identity_pairs(len(reference1))
    cluster1 = build_reference_clusters(reference1, cluster_window_ms=15.0)
    assert all(cid == 1 for cid in cluster1.values()), "fixture must be a single cluster"
    assert select_previous_note(cluster_size - 1, pairs1, reference1, cluster1, lookback_notes=10) is None

    ratios1, blended1, measure1, prev1, w_used1 = _run(pairs1, practice1, reference1, 0.5)
    last_idx = cluster_size - 1
    assert last_idx not in prev1
    assert w_used1[last_idx] == pytest.approx(1.0)
    assert blended1[last_idx] == pytest.approx(measure1[last_idx])


# --------------------------------------------------------------------------
# Test 8: missed reference note -- prev lookup steps back past the gap.
# --------------------------------------------------------------------------


def test_missed_reference_note_prev_steps_back_past_the_gap():
    step = 300.0
    reference = [_note(60 + i, step * i) for i in range(5)]
    # Practice never plays reference index 2 -- it's simply absent from pairs.
    practice = [_note(60, 0.0), _note(61, step), _note(63, 3 * step), _note(64, 4 * step)]
    pairs = [(0, 0), (1, 1), (2, 3), (3, 4)]

    cluster_by_reference_idx = build_reference_clusters(reference)
    # For the pair matching reference index 3 (position 2), prev should be
    # the pair matching reference index 1 (position 1) -- stepping cleanly
    # past the gap where reference index 2 would have been, using ordinary
    # index arithmetic over `pairs`, not reference-index arithmetic.
    assert select_previous_note(2, pairs, reference, cluster_by_reference_idx) == 1

    timing_metadata = {"measure_starts_ms": [0.0, step]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, 0.5, timing_metadata)
    assert practice[2].onset - measure[2] == pytest.approx(0.0)
    assert practice[2].onset - blended[2] == pytest.approx(0.0)
    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 9: pure global tempo scale, no local distortion -- regression baseline.
# --------------------------------------------------------------------------


def test_pure_tempo_scale_reads_near_zero_under_both_formulas():
    step = 300.0
    scale_factor = 0.9
    n_notes = 10

    reference = [_note(60 + i, step * i) for i in range(n_notes)]
    practice = [_note(n.pitch, n.onset * scale_factor) for n in reference]
    pairs = _identity_pairs(n_notes)

    ratios, blended, measure, prev, w_used = _run(
        pairs, practice, reference, 0.5, {"measure_starts_ms": [0.0, 10_000.0]}
    )

    for i in range(n_notes):
        assert practice[i].onset - measure[i] == pytest.approx(0.0, abs=1e-6)
        assert practice[i].onset - blended[i] == pytest.approx(0.0, abs=1e-6)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 10: right-hand trill thinned against a left-hand anchor.
# --------------------------------------------------------------------------


def test_thinned_trill_can_bleed_a_bounded_artifact_into_the_next_lh_note():
    lh_step = 800.0
    trill_step = lh_step / 7.0  # 6 interior positions strictly between LH notes
    trill_e = 25.0  # last surviving trill note is early, every group
    w = 0.5

    reference: list[NoteEvent] = []
    practice: list[NoteEvent] = []
    pairs: list[tuple[int, int]] = []

    def add(pitch: float, onset: float, practice_onset: float | None = None) -> None:
        ref_idx = len(reference)
        reference.append(_note(int(pitch), onset))
        if practice_onset is not None:
            practice.append(_note(int(pitch), practice_onset))
            pairs.append((len(practice) - 1, ref_idx))

    lh_onsets = [0.0, lh_step, 2 * lh_step]
    add(60, lh_onsets[0], lh_onsets[0])
    for group, lh_start in enumerate(lh_onsets[:-1]):
        pitches = [76, 74, 76, 74, 76, 74]
        for j in range(1, 7):  # trill positions 1..6, strictly interior
            onset = lh_start + j * trill_step
            if j in (2, 4):
                add(pitches[j - 1], onset, None)  # dropped -- never played
            elif j == 6:
                add(pitches[j - 1], onset, onset - trill_e)  # last surviving note, early
            else:
                add(pitches[j - 1], onset, onset)
        add(60, lh_onsets[group + 1], lh_onsets[group + 1])

    # A genuine single-measure grid: reference_measure_starts_ms ignores a
    # single-entry measure_starts_ms (needs >= 2 to trust explicit metadata
    # over the inferred-meter fallback), which would otherwise key off the
    # trill's short spacing and fragment this into several small measures,
    # breaking the single-measure assumption the derivation below relies on.
    timing_metadata = {"measure_starts_ms": [0.0, 10_000.0]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, timing_metadata)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    assert ratio_by_measure[0] == pytest.approx(1.0)

    lh_practice_positions = [i for i, (_, ref_idx) in enumerate(pairs) if reference[ref_idx].pitch == 60]
    for lh_pos in lh_practice_positions[1:]:  # skip the very first LH note (no meaningful prev artifact expected)
        practice_idx = pairs[lh_pos][0]
        assert practice[practice_idx].onset - measure[practice_idx] == pytest.approx(0.0)
        assert practice[practice_idx].onset - blended[practice_idx] == pytest.approx((1 - w) * trill_e)

    last_trill_positions = [
        i for i, (_, ref_idx) in enumerate(pairs) if abs(reference[ref_idx].onset - (practice[pairs[i][0]].onset + trill_e)) < 1e-6
    ]
    assert last_trill_positions, "fixture must contain the perturbed last-surviving trill notes"
    for pos in last_trill_positions:
        practice_idx = pairs[pos][0]
        assert practice[practice_idx].onset - measure[practice_idx] == pytest.approx(-trill_e)
        assert practice[practice_idx].onset - blended[practice_idx] == pytest.approx(-trill_e)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Test 11: mistimed note is its own measure's anchor.
# --------------------------------------------------------------------------


def test_late_downbeat_reads_zero_under_measure_anchor_but_blend_recovers_partial_signal():
    step = 900.0
    e_anchor = 50.0
    w = 0.5

    # Measure 0 warmup: two clean notes, so measure 1's ratio comes from real
    # endpoints, not the bootstrap ratio.
    reference = [_note(60, 0.0), _note(61, step / 2.0)]
    practice = [_note(60, 0.0), _note(61, step / 2.0)]

    # Measure 1: late downbeat, then two more notes each performed exactly at
    # their true (unshifted) reference-corresponding absolute time.
    reference += [_note(64, step), _note(65, step + step / 3.0), _note(67, step + 2 * step / 3.0)]
    practice += [_note(64, step + e_anchor), _note(65, step + step / 3.0), _note(67, step + 2 * step / 3.0)]

    pairs = _identity_pairs(len(reference))
    timing_metadata = {"measure_starts_ms": [0.0, step]}
    ratios, blended, measure, prev, w_used = _run(pairs, practice, reference, w, timing_metadata)

    _, _, _, ratio_by_measure = measure_bookkeeping(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    inflated_ratio = (step + e_anchor) / step
    assert ratio_by_measure[1] == pytest.approx(inflated_ratio)

    anchor_idx = 2
    second_idx = 3
    third_idx = 4

    # The anchor's own measure-anchored error collapses to exactly 0 -- the
    # existing blind spot this test targets.
    assert practice[anchor_idx].onset - measure[anchor_idx] == pytest.approx(0.0)
    # But the blend recovers a real, nonzero signal: prev is the warmup's
    # second note (exact), so error_prev(anchor) = e_anchor * step/2 / step
    # = 0.5 * e_anchor (derived from the inflated ratio, not a full recovery
    # of e_anchor, but real signal where the measure-only formula shows none).
    error_prev_anchor = practice[anchor_idx].onset - prev[anchor_idx]
    assert error_prev_anchor == pytest.approx(0.5 * e_anchor)
    assert practice[anchor_idx].onset - blended[anchor_idx] == pytest.approx((1 - w) * 0.5 * e_anchor)

    # The second note inherits the full poisoned-ratio error under the
    # measure-only formula; under the blend its prev *is* the anchor, so
    # expected_prev == expected_measure exactly (same special case as Test 1).
    delta_ref_second = step / 3.0
    expected_measure_error_second = -e_anchor * (1.0 + delta_ref_second / step)
    assert practice[second_idx].onset - measure[second_idx] == pytest.approx(expected_measure_error_second)
    assert practice[second_idx].onset - blended[second_idx] == pytest.approx(expected_measure_error_second)

    # The third note's prev is the second note's *actual* onset (which was
    # genuinely on schedule) -- blending meaningfully reduces the inherited
    # error here rather than just replaying it.
    delta_ref_third = 2.0 * step / 3.0
    expected_measure_error_third = -e_anchor * (1.0 + delta_ref_third / step)
    error_prev_third = practice[third_idx].onset - prev[third_idx]
    expected_blended_error_third = w * expected_measure_error_third + (1 - w) * error_prev_third
    assert practice[third_idx].onset - blended[third_idx] == pytest.approx(expected_blended_error_third)
    assert abs(practice[third_idx].onset - blended[third_idx]) < abs(expected_measure_error_third)

    _assert_all_bounded(blended, measure, prev, practice)


# --------------------------------------------------------------------------
# Parity guard: the measure-anchored term must always equal the production
# formula exactly, since compute_blended_expected_start_times calls it as-is.
# --------------------------------------------------------------------------


def test_blend_measure_term_matches_production_formula_exactly():
    reference = [_note(60, 0.0), _note(62, 500.0), _note(64, 1000.0), _note(65, 1500.0)]
    practice = [_note(60, 100.0), _note(62, 700.0), _note(64, 1300.0), _note(65, 1910.0)]
    pairs = _identity_pairs(4)
    timing_metadata = {"measure_starts_ms": [0.0, 1000.0, 2000.0]}

    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference)
    production = compute_expected_start_times(pairs, practice, reference, ratios, reference_timing_metadata=timing_metadata)
    _, _, measure, _, _ = _run(pairs, practice, reference, w=0.5, timing_metadata=timing_metadata)

    for idx in production:
        assert measure[idx] == pytest.approx(production[idx])

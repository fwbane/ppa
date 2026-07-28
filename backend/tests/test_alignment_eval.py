"""Tier 0 alignment evaluation: synthetic gold + metric self-tests.

These are hermetic (no data files): a reference is constructed in-code, a
perturbation with known ground truth is derived from it, and the aligner's
output is scored. Two kinds of test live here:

1. Metric self-tests -- prove the scoring functions detect the errors they
   claim to, so the numbers in the scorecard can be trusted.
2. Synthetic-gold aligner tests -- run the real ``DTWSequenceAligner`` over
   each perturbation and assert the ground-truth-known outcome.

The trill/fast-run case is split deliberately: its *root cause* (timing-only
performance grouping merging a fast run) is asserted here as a stable unit
fact, while its *consequence* (``fine_align`` dropping material after the bad
patch) is a tracked scorecard number rather than a hard assertion, because a
reliable synthetic reproduction of the tail-drop is content-dependent -- see
``trill_alignment_investigation.md``.
"""

from __future__ import annotations

from types import SimpleNamespace

from alignment_eval import metrics, perturbations
from alignment_eval.scorecard import Scorecard, diff_scorecards, has_regression, metric_direction
from app.alignment.chord_grouping import group_performance_chords, group_reference_chords
from app.alignment.dtw_aligner import DTWSequenceAligner
from app.schemas.note import NoteEvent


def _note(pitch: int, onset: float, duration: float = 300.0, velocity: int = 90) -> NoteEvent:
    return NoteEvent(note_id=f"ref-{pitch}-{int(onset)}", pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def _ascending_reference(count: int = 16, step_ms: float = 500.0, base_pitch: int = 55) -> list[NoteEvent]:
    """Monophonic ascending line; distinct pitches, well separated in time."""
    return [_note(base_pitch + i, i * step_ms) for i in range(count)]


def _chordal_reference(num_chords: int = 8, step_ms: float = 500.0) -> list[NoteEvent]:
    """Block triads, one per beat -- exercises chord grouping / rolls."""
    notes: list[NoteEvent] = []
    for c in range(num_chords):
        root = 60 + c
        for offset in (0, 4, 7):
            notes.append(_note(root + offset, c * step_ms))
    return notes


# --------------------------------------------------------------------------
# Metric self-tests: prove the scorers catch what they claim to.
# --------------------------------------------------------------------------


def test_pairing_scores_perfect_when_pairs_match_truth():
    ref = _ascending_reference(8)
    truth = perturbations.identity(ref)
    pairs = [(i, i) for i in range(len(ref))]
    scores = metrics.pairing_scores(pairs, truth, ref)
    assert scores["recall"] == 1.0
    assert scores["precision"] == 1.0
    assert scores["false_match_rate"] == 0.0


def test_pairing_scores_flags_wrong_pitch_and_far_onset():
    ref = _ascending_reference(8)
    truth = perturbations.identity(ref)
    # Pair practice note 0 to reference note 5: wrong pitch, far onset.
    scores = metrics.pairing_scores([(0, 5)], truth, ref)
    assert scores["precision"] == 0.0
    assert scores["recall"] == 0.0


def test_pairing_scores_counts_injected_note_as_false_match():
    ref = _ascending_reference(6)
    truth = perturbations.inject_wrong_notes(ref, count=2, seed=1)
    injected = [p for p in range(len(truth.practice_notes)) if p not in truth.expected_pairs]
    assert injected, "builder should have inserted unmatched practice notes"
    # Aligner wrongly matches an injected note to some reference note.
    pairs = [(injected[0], 0)]
    scores = metrics.pairing_scores(pairs, truth, ref)
    assert scores["false_match_rate"] == 1.0


def test_monotonicity_counts_large_time_map_inversions():
    ref = _ascending_reference(4)
    practice = [_note(55, 0.0), _note(56, 900.0), _note(57, 300.0), _note(58, 1200.0)]
    # ref index i pairs practice i; onsets go 0,900,300,1200 -> one backward
    # step of 600ms, well past the default 250ms tolerance.
    pairs = [(0, 0), (1, 1), (2, 2), (3, 3)]
    result = metrics.monotonicity(pairs, practice, ref)
    assert result["violations"] == 1.0
    assert result["raw_violations"] == 1.0


def test_monotonicity_tolerates_small_backward_steps():
    ref = _ascending_reference(4)
    # A 50ms back-step (voicing/roll noise) followed by forward motion: it is
    # a raw inversion but below tolerance, so it must not count as a violation.
    practice = [_note(55, 0.0), _note(56, 900.0), _note(57, 850.0), _note(58, 1200.0)]
    pairs = [(0, 0), (1, 1), (2, 2), (3, 3)]
    result = metrics.monotonicity(pairs, practice, ref)
    assert result["raw_violations"] == 1.0  # the 900->850 step is still seen
    assert result["violations"] == 0.0  # but not counted -- 50ms < 250ms tolerance


def test_identification_scores_penalize_spurious_reference():
    scores = metrics.identification_scores(found_reference_ids=["a", "b", "x"], expected_reference_ids=["a", "b"])
    assert scores["recall"] == 1.0
    assert scores["false_positive"] == 1.0
    assert scores["precision"] == 2 / 3


def _boundary(reference_id: str, confidence: float) -> SimpleNamespace:
    """Minimal stand-in for a coarse SegmentBoundary: the ranking metrics only
    read reference_id and confidence_score."""
    return SimpleNamespace(reference_id=reference_id, confidence_score=confidence)


def test_precision_at_k_rewards_confidence_ranking_not_just_presence():
    # The true piece ("target") is present but only one of many matches. What
    # matters is that it ranks at the top by confidence, not that spurious
    # low-confidence matches also exist below it.
    boundaries = [
        _boundary("target", 0.95),
        _boundary("spurious1", 0.4),
        _boundary("spurious2", 0.35),
    ]
    # Only 1 relevant reference exists, so precision@5 is capped by references
    # found (3): 1 hit / min(5, 3) == 1/3.
    assert metrics.identification_precision_at_k(boundaries, ["target"], k=5) == 1 / 3
    # Two expected, both ranked in the top: full precision over what ranked.
    boundaries2 = [_boundary("a", 0.9), _boundary("b", 0.8), _boundary("x", 0.2)]
    assert metrics.identification_precision_at_k(boundaries2, ["a", "b"], k=5) == 2 / 3


def test_target_rank_reports_confidence_position_and_none_when_absent():
    boundaries = [
        _boundary("distractor_hi", 0.99),
        _boundary("target", 0.9),
        _boundary("distractor_lo", 0.1),
    ]
    assert metrics.identification_target_rank(boundaries, "target") == 2
    assert metrics.identification_target_rank(boundaries, "never_matched") is None


def test_metric_direction_inherits_from_leaf():
    assert metric_direction("tier0.identity.recall") == 1
    assert metric_direction("tier1.scales.false_match_rate") == -1
    assert metric_direction("something.wall_clock_s") == -1
    assert metric_direction("mystery.metric") == 0


def test_scorecard_diff_classifies_regression_by_direction():
    baseline = Scorecard("base", {"a.recall": 0.9, "b.false_match_rate": 0.1})
    current = Scorecard("cur", {"a.recall": 0.7, "b.false_match_rate": 0.05})
    deltas = {d.key: d for d in diff_scorecards(baseline, current)}
    assert deltas["a.recall"].status == "regressed"  # recall dropped -> bad
    assert deltas["b.false_match_rate"].status == "improved"  # fewer false matches -> good
    assert has_regression(list(deltas.values()))


# --------------------------------------------------------------------------
# Synthetic-gold aligner tests: known-correct outcomes on the real aligner.
# --------------------------------------------------------------------------


def _fine_pairs(aligner: DTWSequenceAligner, truth: perturbations.GroundTruth, reference_notes):
    return aligner.fine_align(practice_segment=truth.practice_notes, reference_notes=reference_notes)


def test_identity_recovers_every_pair():
    ref = _ascending_reference(16)
    truth = perturbations.identity(ref)
    pairs = _fine_pairs(DTWSequenceAligner(), truth, ref)
    scores = metrics.pairing_scores(pairs, truth, ref)
    assert scores["recall"] == 1.0
    assert scores["false_match_rate"] == 0.0


def test_drop_passage_matches_survivors_and_drops_only_the_gap():
    ref = _ascending_reference(18)
    truth = perturbations.drop_passage(ref, start_frac=0.4, end_frac=0.6)
    assert truth.expected_unmatched_ref, "a passage should have been dropped"
    pairs = _fine_pairs(DTWSequenceAligner(), truth, ref)
    scores = metrics.pairing_scores(pairs, truth, ref)
    assert scores["recall"] == 1.0  # every surviving note recovered
    # No dropped reference note should have been (wrongly) matched.
    matched_ref = {r for _, r in pairs}
    assert not (matched_ref & truth.expected_unmatched_ref)


def test_injected_wrong_notes_are_left_unmatched():
    ref = _ascending_reference(16)
    truth = perturbations.inject_wrong_notes(ref, count=6, seed=0)
    pairs = _fine_pairs(DTWSequenceAligner(), truth, ref)
    scores = metrics.pairing_scores(pairs, truth, ref)
    assert scores["recall"] == 1.0  # real notes still found
    assert scores["false_match_rate"] == 0.0  # spurious notes rejected


def test_rolled_chords_still_match_every_note():
    ref = _chordal_reference(8)
    truth = perturbations.roll_chords(ref, spread_ms=120.0)
    pairs = _fine_pairs(DTWSequenceAligner(), truth, ref)
    scores = metrics.pairing_scores(pairs, truth, ref)
    assert scores["recall"] >= 0.9


def test_tempo_scaling_is_robust_both_directions():
    ref = _ascending_reference(16)
    for factor in (0.8, 1.25):
        truth = perturbations.tempo_scale(ref, factor)
        pairs = _fine_pairs(DTWSequenceAligner(), truth, ref)
        scores = metrics.pairing_scores(pairs, truth, ref)
        assert scores["recall"] >= 0.85, f"tempo {factor} recall {scores['recall']}"


def test_coarse_identification_picks_the_right_reference_among_distractors():
    from app.alignment.base import ReferencePiece

    target = _ascending_reference(12, base_pitch=60)
    truth = perturbations.identity(target)
    # Practice = the target performance embedded after some unrelated lead-in.
    practice = [_note(30 + i, i * 400.0) for i in range(4)]
    offset = 4000.0
    practice += [
        NoteEvent(note_id=f"p-{i}", pitch=n.pitch, onset=offset + n.onset, duration=n.duration, velocity=n.velocity)
        for i, n in enumerate(truth.practice_notes)
    ]
    library = [
        ReferencePiece(reference_id="target", notes=target, title="target etude"),
        ReferencePiece(reference_id="distractor", notes=_ascending_reference(12, base_pitch=90), title="other etude"),
    ]
    boundaries = DTWSequenceAligner().coarse_align(practice_notes=practice, reference_library=library)
    found = {b.reference_id for b in boundaries}
    scores = metrics.identification_scores(found, ["target"])
    assert scores["recall"] == 1.0
    assert "distractor" not in found  # no spurious match on unrelated material


# --------------------------------------------------------------------------
# Trill/fast-run: root cause asserted; tail-drop tracked (see doc).
# --------------------------------------------------------------------------


def test_fast_run_root_cause_performance_grouper_merges_single_note_run():
    """The documented root cause: a fast single-note run is merged into
    multi-note chords by the timing-only performance grouper, while the
    reference keeps them as single notes -- guaranteeing chord-set mismatch.
    """
    # Six distinct pitches, 40 ms apart: a fast run, no repeated pitch.
    run = [_note(72 + i, i * 40.0, duration=60.0) for i in range(6)]

    reference_chords = group_reference_chords(run, window_ms=30.0)
    performance_chords = group_performance_chords(run, max_adjacent_gap_ms=70.0, max_span_ms=350.0)

    assert all(len(c.pitches) == 1 for c in reference_chords), "reference should stay single notes"
    assert any(len(c.pitches) > 1 for c in performance_chords), "performance grouper merges the fast run"

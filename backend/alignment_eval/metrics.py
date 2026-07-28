"""Alignment-quality metrics.

Two families:

- *Ground-truth metrics* (Tier 0): compare the aligner's note pairs against
  a ``GroundTruth`` known by construction. A produced pair is judged correct
  at the (pitch, reference-onset) level rather than by raw reference index,
  so that when several reference notes share a pitch at nearly the same time
  the metric does not punish the aligner for an arbitrary-but-equivalent
  index choice. This tolerance is deliberately tight (``onset_tol_ms``) so a
  note grabbed from the wrong place in time still counts as wrong.

- *Label-free metrics* (Tiers 1-2): coverage, self-consistency
  (monotonicity), coarse identification precision/recall against a manifest,
  and repeat evidence. These need no per-note annotation.

All functions take the exact index spaces the aligner uses:
``produced_pairs`` is the ``list[(practice_idx, reference_idx)]`` returned by
``fine_align``; ``reference_notes``/``practice_notes`` are the lists passed to
it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from alignment_eval.perturbations import GroundTruth
from app.schemas.note import NoteEvent

DEFAULT_ONSET_TOL_MS = 60.0

# A paired practice onset stepping *backwards* by less than this as we sweep
# the reference forward is treated as noise, not a time-map inversion: rolled
# chords, within-beat voicing reorderings and the note-assignment window's
# slack routinely produce tiny local back-steps on a perfectly good
# performance (empirically ~0.14 rate on clean real data). A genuine
# repeat/restart jumps the practice clock back by seconds, well past this.
DEFAULT_MIN_BACKWARD_MS = 250.0


def _pair_is_correct(
    practice_idx: int,
    reference_idx: int,
    truth: GroundTruth,
    reference_notes: Sequence[NoteEvent],
    onset_tol_ms: float,
) -> bool:
    """A pair is correct iff the practice note was expected to match *and*
    the reference note it landed on has the expected pitch and (within
    tolerance) the expected reference-timeline onset."""
    expected = truth.expected_pairs.get(practice_idx)
    if expected is None:
        return False
    landed = reference_notes[reference_idx]
    target = reference_notes[expected]
    return landed.pitch == target.pitch and abs(landed.onset - target.onset) <= onset_tol_ms


def pairing_scores(
    produced_pairs: Sequence[tuple[int, int]],
    truth: GroundTruth,
    reference_notes: Sequence[NoteEvent],
    *,
    onset_tol_ms: float = DEFAULT_ONSET_TOL_MS,
) -> dict[str, float]:
    """Precision, recall and false-match rate against known ground truth.

    - ``precision``: fraction of produced pairs that are correct. With no
      pairs produced it is 1.0 (vacuously no wrong pairs); ``recall`` carries
      the "found nothing" signal.
    - ``recall``: fraction of expected pairs the aligner recovered correctly.
    - ``false_match_rate``: fraction of produced pairs whose practice note was
      an inserted/wrong note that should have stayed unmatched.
    """
    correct = 0
    false_matches = 0
    matched_expected: set[int] = set()
    for practice_idx, reference_idx in produced_pairs:
        if _pair_is_correct(practice_idx, reference_idx, truth, reference_notes, onset_tol_ms):
            correct += 1
            matched_expected.add(practice_idx)
        if practice_idx not in truth.expected_pairs:
            false_matches += 1

    produced = len(produced_pairs)
    expected = len(truth.expected_pairs)
    return {
        "precision": correct / produced if produced else 1.0,
        "recall": len(matched_expected) / expected if expected else 1.0,
        "false_match_rate": false_matches / produced if produced else 0.0,
    }


def pairing_recall_in_ref_range(
    produced_pairs: Sequence[tuple[int, int]],
    truth: GroundTruth,
    reference_notes: Sequence[NoteEvent],
    ref_indices: Iterable[int],
    *,
    onset_tol_ms: float = DEFAULT_ONSET_TOL_MS,
) -> float | None:
    """Recall restricted to expected pairs whose reference note is in
    ``ref_indices``. Returns None if no expected pair falls in that set.

    This is the trill/fast-run regression probe: measure recall over the
    reference material *after* a compressed region to detect the
    ``fine_align`` tail-drop, independent of how the bad region itself scored.
    """
    ref_set = set(ref_indices)
    expected_here = {p for p, r in truth.expected_pairs.items() if r in ref_set}
    if not expected_here:
        return None
    matched = {
        practice_idx
        for practice_idx, reference_idx in produced_pairs
        if practice_idx in expected_here
        and _pair_is_correct(practice_idx, reference_idx, truth, reference_notes, onset_tol_ms)
    }
    return len(matched) / len(expected_here)


def reference_coverage(produced_pairs: Sequence[tuple[int, int]], num_reference_notes: int) -> float:
    """Fraction of distinct reference notes that received any pair.

    Label-free: the primary "did we explain the material" signal for real
    performances where per-note truth is unavailable.
    """
    if num_reference_notes <= 0:
        return 0.0
    matched_ref = {reference_idx for _, reference_idx in produced_pairs}
    return len(matched_ref) / num_reference_notes


def monotonicity(
    produced_pairs: Sequence[tuple[int, int]],
    practice_notes: Sequence[NoteEvent],
    reference_notes: Sequence[NoteEvent],
    *,
    min_backward_ms: float = DEFAULT_MIN_BACKWARD_MS,
) -> dict[str, float]:
    """Self-consistency check needing no labels: sorted by reference onset,
    the paired practice onsets should be non-decreasing. A backward step is a
    time-map inversion -- a strong smell of corrupted alignment.

    Only a backward step larger than ``min_backward_ms`` counts as a
    ``violation``: on a clean performance tiny local back-steps (rolled
    chords, voicing order, assignment-window slack) are ever-present and
    swamp the signal, so an untolerated count cannot distinguish a genuine
    repeat from clean noise. ``raw_violations`` keeps the untolerated count
    for reference.

    (A genuine repeat can legitimately produce large inversions; that is why
    this is a reported signal, not a hard pass/fail, and is per-segment.)
    """
    ordered = sorted(produced_pairs, key=lambda pair: reference_notes[pair[1]].onset)
    practice_onsets = [practice_notes[practice_idx].onset for practice_idx, _ in ordered]
    steps = list(zip(practice_onsets, practice_onsets[1:]))
    raw_inversions = sum(1 for prev, cur in steps if cur < prev)
    inversions = sum(1 for prev, cur in steps if prev - cur > min_backward_ms)
    comparisons = max(1, len(practice_onsets) - 1)
    return {
        "violations": float(inversions),
        "violation_rate": inversions / comparisons,
        "raw_violations": float(raw_inversions),
    }


def identification_scores(
    found_reference_ids: Iterable[str],
    expected_reference_ids: Iterable[str],
) -> dict[str, float]:
    """Coarse-stage precision/recall of *which references* were detected.

    The scale/arp false-positive case both planning docs worry about shows up
    here as precision < 1 (spurious references reported).
    """
    found = set(found_reference_ids)
    expected = set(expected_reference_ids)
    true_pos = len(found & expected)
    false_pos = len(found - expected)
    false_neg = len(expected - found)
    return {
        "precision": true_pos / (true_pos + false_pos) if (true_pos + false_pos) else 1.0,
        "recall": true_pos / (true_pos + false_neg) if (true_pos + false_neg) else 1.0,
        "true_positive": float(true_pos),
        "false_positive": float(false_pos),
        "false_negative": float(false_neg),
    }


def _best_confidence_by_reference(boundaries: Iterable) -> dict[str, float]:
    """Collapse coarse matches to each reference's single best-confidence
    match -- the shared basis for the ranking metrics below."""
    best: dict[str, float] = {}
    for boundary in boundaries:
        rid = boundary.reference_id
        if rid not in best or boundary.confidence_score > best[rid]:
            best[rid] = boundary.confidence_score
    return best


def identification_precision_at_k(
    boundaries: Iterable,
    expected_reference_ids: Iterable[str],
    k: int = 5,
) -> float:
    """Confidence-ranked precision@k over coarse matches.

    ``identification_scores`` is a *set* metric: it is blind to whether the
    true reference was reported with top confidence or buried under a hundred
    spurious low-confidence matches. This metric ranks each reference by its
    best-confidence match and asks what fraction of the top ``k`` are
    expected -- directly measuring the coverage-weighted-confidence fix that
    was meant to float true pieces to the top of the list.

    Divided by ``min(k, references_found)`` so a file that legitimately
    contains fewer than ``k`` distinct references is not penalised for the
    shortfall (precision over what was actually ranked).
    """
    best = _best_confidence_by_reference(boundaries)
    ranked = sorted(best, key=lambda rid: best[rid], reverse=True)
    expected = set(expected_reference_ids)
    denom = min(k, len(ranked))
    if denom == 0:
        return 1.0
    hits = sum(1 for rid in ranked[:k] if rid in expected)
    return hits / denom


def identification_target_rank(boundaries: Iterable, target_reference_id: str) -> int | None:
    """1-based rank of ``target_reference_id`` among references ordered by
    best-confidence match (rank 1 = highest confidence). None if the target
    was never matched. The pre/post-fix headline number: the true piece went
    from rank ~51 to rank 1."""
    best = _best_confidence_by_reference(boundaries)
    ranked = sorted(best, key=lambda rid: best[rid], reverse=True)
    for rank, rid in enumerate(ranked, start=1):
        if rid == target_reference_id:
            return rank
    return None


def repeat_evidence(boundaries: Iterable, reference_id: str) -> int:
    """Count coarse matches for one reference. >=2 non-overlapping matches is
    the aligner's designed signal that a passage was replayed/restarted."""
    return sum(1 for boundary in boundaries if boundary.reference_id == reference_id)

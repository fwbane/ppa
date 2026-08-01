"""Candidate blended timing-error metric: measure-anchored + previous-note-anchored.

Experimental comparison harness for the design in ``timing_error_blend_plan.md``
at the repo root. Does **not** touch ``app/services/metrics.py``'s production
formula (``compute_expected_start_times``) -- it's called as-is for the
measure-anchored term. The per-measure ``ratio_by_measure`` bookkeeping that
function computes internally (and doesn't expose) is duplicated here in
``measure_bookkeeping`` so the previous-note-anchored term can reuse the exact
same ratio rather than introducing a second, independently-varying one -- see
the plan's "Ratio-source resolution" for why reusing
``compute_tempo_ratios_for_pairs``'s own ratio at its own anchor is an
algebraic no-op.
"""

from __future__ import annotations

from app.schemas.note import NoteEvent
from app.services.measure_timing import assign_measure_indices, reference_measure_starts_ms
from app.services.metrics import build_reference_clusters, compute_expected_start_times


def measure_bookkeeping(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    ratios: list[float],
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
) -> tuple[list[float], list[int], dict[int, float], dict[int, float]]:
    """Recompute measure_starts / ratio_by_measure exactly as
    ``compute_expected_start_times`` does internally, so tests and the
    previous-note term can read the same per-measure ratio it used.
    """
    measure_starts = reference_measure_starts_ms(
        reference_notes, reference_title=reference_title, timing_metadata=reference_timing_metadata
    )
    reference_measure_indices = assign_measure_indices(reference_notes, measure_starts)
    first_onset_by_measure: dict[int, float] = {}
    for practice_idx, reference_idx in ordered_alignment_pairs:
        measure_idx = reference_measure_indices[reference_idx] if reference_measure_indices else 0
        onset = practice_notes[practice_idx].onset
        existing = first_onset_by_measure.get(measure_idx)
        if existing is None or onset < existing:
            first_onset_by_measure[measure_idx] = onset

    ratio_by_measure: dict[int, float] = {}
    bootstrap_ratio = ratios[0] if ratios else 1.0
    max_measure_idx = max((reference_measure_indices[ref_idx] for _, ref_idx in ordered_alignment_pairs), default=0)
    for measure_idx in range(max_measure_idx + 1):
        if measure_idx == 0:
            ratio_by_measure[measure_idx] = max(bootstrap_ratio, 1e-6)
            continue
        previous_ratio = ratio_by_measure.get(measure_idx - 1, max(bootstrap_ratio, 1e-6))
        current_practice_start = first_onset_by_measure.get(measure_idx)
        previous_practice_start = first_onset_by_measure.get(measure_idx - 1)
        if (
            current_practice_start is None
            or previous_practice_start is None
            or measure_idx >= len(measure_starts)
            or abs(measure_starts[measure_idx] - measure_starts[measure_idx - 1]) < 1e-6
        ):
            ratio_by_measure[measure_idx] = previous_ratio
            continue
        practice_span = current_practice_start - previous_practice_start
        reference_span = measure_starts[measure_idx] - measure_starts[measure_idx - 1]
        if practice_span <= 0.0:
            ratio_by_measure[measure_idx] = previous_ratio
            continue
        ratio_by_measure[measure_idx] = max(practice_span / reference_span, 1e-6)

    return measure_starts, reference_measure_indices, first_onset_by_measure, ratio_by_measure


def select_previous_note(
    position: int,
    ordered_alignment_pairs: list[tuple[int, int]],
    reference_notes: list[NoteEvent],
    cluster_by_reference_idx: dict[int, int | None],
    lookback_notes: int = 10,
) -> int | None:
    """Nearest earlier position (index into ``ordered_alignment_pairs``) not in
    the same reference cluster as the note at ``position``, within a bounded
    backward lookback. Returns ``None`` if no valid candidate exists.

    Skip a candidate only when *both* cluster ids are non-``None`` and equal --
    two ordinary single notes both have ``cluster_id=None``, and treating
    ``None == None`` as "same cluster" would skip everything in monophonic
    material, silently forcing the ``w=1`` fallback everywhere.
    """
    _, current_reference_idx = ordered_alignment_pairs[position]
    current_cluster = cluster_by_reference_idx.get(current_reference_idx)
    current_reference_onset = reference_notes[current_reference_idx].onset

    search_start = max(0, position - lookback_notes)
    for candidate_position in range(position - 1, search_start - 1, -1):
        _, candidate_reference_idx = ordered_alignment_pairs[candidate_position]
        candidate_cluster = cluster_by_reference_idx.get(candidate_reference_idx)
        if current_cluster is not None and candidate_cluster is not None and candidate_cluster == current_cluster:
            continue
        candidate_reference_onset = reference_notes[candidate_reference_idx].onset
        if candidate_reference_onset >= current_reference_onset:
            # Defensive only: pairs are ordered by reference onset, so this
            # should be unreachable. Treat it as "not a valid prev" rather
            # than extrapolating from a non-positive reference delta.
            continue
        return candidate_position
    return None


def compute_blended_expected_start_times(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    ratios: list[float],
    w: float,
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
    cluster_window_ms: float = 15.0,
    lookback_notes: int = 10,
) -> tuple[dict[int, float], dict[int, float], dict[int, float], dict[int, float]]:
    """Blend measure-anchored and previous-note-anchored expected onsets.

    ``expected_i = w * expected_measure_i + (1 - w) * expected_prev_i``, where
    ``expected_prev_i`` reuses the *same* per-measure ratio as
    ``expected_measure_i`` (see module docstring). Falls back to ``w=1`` for
    any note with no valid ``prev`` within the lookback bound.

    Returns ``(blended, expected_measure, expected_prev, w_used)``, all keyed
    by practice index. ``expected_prev`` only has entries for notes that found
    a valid ``prev``; ``w_used`` records the effective ``w`` per note (1.0
    where the fallback fired) so callers/tests can tell fallback notes apart
    from a genuinely chosen ``w``.
    """
    expected_measure = compute_expected_start_times(
        ordered_alignment_pairs,
        practice_notes,
        reference_notes,
        ratios,
        reference_title=reference_title,
        reference_timing_metadata=reference_timing_metadata,
    )
    if not ordered_alignment_pairs:
        return {}, {}, {}, {}

    cluster_by_reference_idx = build_reference_clusters(reference_notes, cluster_window_ms=cluster_window_ms)
    _, reference_measure_indices, _, ratio_by_measure = measure_bookkeeping(
        ordered_alignment_pairs,
        practice_notes,
        reference_notes,
        ratios,
        reference_title=reference_title,
        reference_timing_metadata=reference_timing_metadata,
    )

    expected_prev: dict[int, float] = {}
    blended: dict[int, float] = {}
    w_used: dict[int, float] = {}

    for position, (practice_idx, reference_idx) in enumerate(ordered_alignment_pairs):
        measure_idx = reference_measure_indices[reference_idx] if reference_measure_indices else 0
        ratio = ratio_by_measure.get(measure_idx, 1.0)

        prev_position = select_previous_note(
            position,
            ordered_alignment_pairs,
            reference_notes,
            cluster_by_reference_idx,
            lookback_notes=lookback_notes,
        )
        if prev_position is None:
            blended[practice_idx] = expected_measure[practice_idx]
            w_used[practice_idx] = 1.0
            continue

        prev_practice_idx, prev_reference_idx = ordered_alignment_pairs[prev_position]
        prev_practice_onset = practice_notes[prev_practice_idx].onset
        reference_delta = reference_notes[reference_idx].onset - reference_notes[prev_reference_idx].onset
        prev_expected = prev_practice_onset + (reference_delta * ratio)

        expected_prev[practice_idx] = prev_expected
        blended[practice_idx] = (w * expected_measure[practice_idx]) + ((1 - w) * prev_expected)
        w_used[practice_idx] = w

    return blended, expected_measure, expected_prev, w_used

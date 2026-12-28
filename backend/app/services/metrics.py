"""Metric primitives for performance and reference analysis."""

from __future__ import annotations

from statistics import fmean, median

from app.schemas.note import AlignedNote, NoteEvent
from app.services.measure_timing import assign_measure_indices, reference_measure_starts_ms


def build_reference_clusters(
    reference_notes: list[NoteEvent],
    cluster_window_ms: float = 15.0,
) -> dict[int, int | None]:
    """Assign cluster IDs to reference notes using a strict '< window' rule.

    This window is about detecting genuine chords in the (quantized) score --
    true simultaneous notes have onsets within a few ms of each other, if not
    exactly equal. It's deliberately tighter than compute_togetherness_score's
    window below, which instead tolerates human performance timing
    imprecision around an already-established cluster. Using the looser value
    here too used to misclassify fast monophonic ornaments (trills, turns,
    grace-note runs) as chords whenever their onset spacing happened to land
    under the window, even though consecutive notes' durations don't overlap
    at all -- see reference_repository.get_historical_note_averages and
    PerformanceAnalyzer for the two window values' distinct call sites.
    """
    if not reference_notes:
        return {}

    ordered = sorted(
        enumerate(reference_notes),
        key=lambda item: (item[1].onset, item[1].pitch),
    )
    clusters: dict[int, int | None] = {idx: None for idx, _ in ordered}

    active_group: list[int] = [ordered[0][0]]
    group_start_onset = ordered[0][1].onset
    next_cluster_id = 1

    for note_idx, note in ordered[1:]:
        if (note.onset - group_start_onset) < cluster_window_ms:
            active_group.append(note_idx)
            continue

        if len(active_group) > 1:
            for grouped_idx in active_group:
                clusters[grouped_idx] = next_cluster_id
            next_cluster_id += 1

        active_group = [note_idx]
        group_start_onset = note.onset

    if len(active_group) > 1:
        for grouped_idx in active_group:
            clusters[grouped_idx] = next_cluster_id

    return clusters


def compute_tempo_ratios_for_pairs(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    lookback_notes: int = 10,
) -> list[float]:
    """Compute local tempo ratio R_n across aligned note pairs.

    Consecutive pairs whose reference onsets are within 1e-9 ms of the
    group's first pair form an *onset group* (a chord). A group's reference
    onset is that shared value; its practice onset is the median of its
    pairs' practice onsets, so a rolled chord counts once, at its middle.

    For group ``g`` the anchors are the previous ``lookback_notes`` onset
    groups (the parameter counts onset groups, not pairs). For each anchor
    ``a`` with a positive reference difference the slope is
    ``(practice_onset_g - practice_onset_a) / (ref_onset_g - ref_onset_a)``,
    and the group's ratio is the median of these slopes, floored at 1e-6.
    The median means one early/late group moves its own ratio but not later
    ones, where it is a single outlying anchor. Every pair in a group gets
    the group's ratio. The first group uses ``initial_ratio``; a group with
    no anchor at a positive reference difference carries the previous ratio
    forward.
    """
    if not ordered_alignment_pairs:
        return []

    initial_ratio = 1.0
    if len(ordered_alignment_pairs) > 1:
        first_practice_idx, first_reference_idx = ordered_alignment_pairs[0]
        for candidate_practice_idx, candidate_reference_idx in ordered_alignment_pairs[1:]:
            ref_delta = reference_notes[candidate_reference_idx].onset - reference_notes[first_reference_idx].onset
            if abs(ref_delta) < 1e-9:
                continue
            practice_delta = practice_notes[candidate_practice_idx].onset - practice_notes[first_practice_idx].onset
            initial_ratio = max(practice_delta / ref_delta, 1e-6)
            break

    # (reference onset, practice onsets) per onset group, in arrival order.
    groups: list[tuple[float, list[float]]] = []
    for practice_idx, reference_idx in ordered_alignment_pairs:
        ref_onset = reference_notes[reference_idx].onset
        practice_onset = practice_notes[practice_idx].onset
        if groups and abs(ref_onset - groups[-1][0]) <= 1e-9:
            groups[-1][1].append(practice_onset)
        else:
            groups.append((ref_onset, [practice_onset]))
    group_onsets = [(ref_onset, median(practice_onsets)) for ref_onset, practice_onsets in groups]

    ratios: list[float] = []
    ratio = initial_ratio
    for group_idx, (ref_onset, practice_onset) in enumerate(group_onsets):
        if group_idx > 0:
            slopes = [
                (practice_onset - anchor_practice) / (ref_onset - anchor_ref)
                for anchor_ref, anchor_practice in group_onsets[max(0, group_idx - lookback_notes) : group_idx]
                if ref_onset - anchor_ref > 1e-9
            ]
            if slopes:
                ratio = max(median(slopes), 1e-6)
        ratios.extend([ratio] * len(groups[group_idx][1]))

    return ratios


def compute_tempo_ratio_delta(ratios: list[float]) -> list[float]:
    """Signed change in local tempo ratio vs. the previous aligned note.

    Positive = playing faster than the previous note's local pace
    (accelerating), negative = slower (decelerating). Same input as
    compute_tempo_evenness, but keeps the sign instead of collapsing it to
    an unsigned smoothness score -- used only for direction-aware coloring
    (see PerformanceAnalyzer/colorModes.js), not the evenness score itself.
    """
    if not ratios:
        return []

    deltas = [0.0]
    for idx in range(1, len(ratios)):
        deltas.append(ratios[idx] - ratios[idx - 1])
    return deltas


def compute_expected_start_times(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    ratios: list[float],
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
) -> dict[int, float]:
    """Estimate expected note starts using previous-measure tempo ratios."""
    expected_by_practice_idx: dict[int, float] = {}
    if not ordered_alignment_pairs:
        return expected_by_practice_idx

    measure_starts = reference_measure_starts_ms(
        reference_notes,
        reference_title=reference_title,
        timing_metadata=reference_timing_metadata,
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

    for practice_idx, reference_idx in ordered_alignment_pairs:
        reference_note = reference_notes[reference_idx]
        measure_idx = reference_measure_indices[reference_idx] if reference_measure_indices else 0
        measure_start_ref = measure_starts[min(measure_idx, len(measure_starts) - 1)] if measure_starts else 0.0
        measure_start_practice = first_onset_by_measure.get(measure_idx, practice_notes[practice_idx].onset)
        ratio = ratio_by_measure.get(measure_idx, max(bootstrap_ratio, 1e-6))
        offset_from_measure_start = reference_note.onset - measure_start_ref
        expected_by_practice_idx[practice_idx] = measure_start_practice + (offset_from_measure_start * ratio)

    return expected_by_practice_idx


def compute_dynamic_jerkiness(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent] | None = None,
    max_pitch_distance: int | None = None,
    neighbour_window: int | None = None,
) -> dict[int, float | None]:
    """Compute velocity jerk magnitude per aligned note.

    Jerk is ``abs(v_next - 2 * v_n + v_prev) / 127``. With
    ``max_pitch_distance=None`` the neighbours are simply the adjacent pairs in
    ``ordered_alignment_pairs`` (and the first and last pair get 0).

    With ``max_pitch_distance`` set, neighbours are register-aware so that
    alternating melody and accompaniment notes are not compared with each
    other: the previous neighbour is the nearest earlier pair among the
    preceding ``neighbour_window`` pairs (default 16) whose practice pitch is
    within ``max_pitch_distance`` semitones of note ``n``'s, and the next
    neighbour is the same looking forward. Chord mates -- pairs whose reference
    onset is within ``1e-9`` of note ``n``'s -- are never neighbours (they
    still count towards the window), so the value measures change over time,
    not voicing. ``reference_notes`` is required in this mode for those
    onsets. A note missing either neighbour gets ``None`` (no measurement),
    not 0.
    """
    jerk_by_practice_idx: dict[int, float | None] = {}
    if not ordered_alignment_pairs:
        return jerk_by_practice_idx

    if max_pitch_distance is not None:
        if reference_notes is None:
            raise ValueError("reference_notes is required when max_pitch_distance is set")
        window = 16 if neighbour_window is None else neighbour_window
        count = len(ordered_alignment_pairs)

        def find_neighbour(idx: int, others: range) -> int | None:
            practice_idx, reference_idx = ordered_alignment_pairs[idx]
            pitch = practice_notes[practice_idx].pitch
            onset = reference_notes[reference_idx].onset
            for other in others:
                other_practice_idx, other_reference_idx = ordered_alignment_pairs[other]
                if abs(reference_notes[other_reference_idx].onset - onset) <= 1e-9:
                    continue
                candidate = practice_notes[other_practice_idx]
                if abs(candidate.pitch - pitch) <= max_pitch_distance:
                    return candidate.velocity
            return None

        for idx, (practice_idx, _) in enumerate(ordered_alignment_pairs):
            prev_velocity = find_neighbour(idx, range(idx - 1, max(idx - window, 0) - 1, -1))
            next_velocity = find_neighbour(idx, range(idx + 1, min(idx + window, count - 1) + 1))
            if prev_velocity is None or next_velocity is None:
                jerk_by_practice_idx[practice_idx] = None
                continue
            current_velocity = practice_notes[practice_idx].velocity
            jerk_by_practice_idx[practice_idx] = (
                abs(next_velocity - (2 * current_velocity) + prev_velocity) / 127.0
            )
        return jerk_by_practice_idx

    for idx, (practice_idx, _) in enumerate(ordered_alignment_pairs):
        if idx == 0 or idx == (len(ordered_alignment_pairs) - 1):
            jerk_by_practice_idx[practice_idx] = 0.0
            continue

        prev_velocity = practice_notes[ordered_alignment_pairs[idx - 1][0]].velocity
        current_velocity = practice_notes[practice_idx].velocity
        next_velocity = practice_notes[ordered_alignment_pairs[idx + 1][0]].velocity
        jerk = abs(next_velocity - (2 * current_velocity) + prev_velocity) / 127.0
        jerk_by_practice_idx[practice_idx] = jerk

    return jerk_by_practice_idx


# Gain applied to |delta R| before the 1 / (1 + x) squash. Since the local
# tempo ratio became a median slope over previous onset groups (Task 5.2b),
# |delta R| is about 7-8x smaller than before, so an unscaled evenness bunched
# near 1.0 and its error_cost share contributed almost nothing. 8 restores the
# old spread (pooled mean ~0.83, std ~0.21).
TEMPO_EVENNESS_GAIN = 8.0


def compute_tempo_evenness(ratios: list[float]) -> list[float]:
    """Convert local tempo ratios into an evenness score in [0, 1]."""
    if not ratios:
        return []

    evenness = [1.0]
    for idx in range(1, len(ratios)):
        delta = abs(ratios[idx] - ratios[idx - 1])
        evenness.append(1.0 / (1.0 + TEMPO_EVENNESS_GAIN * delta))
    return evenness


def compute_error_cost(
    signed_timing_error: float,
    pitch_mismatch_error: float,
    duration_error: float,
    reference_duration: float,
    dynamic_jerkiness: float | None,
    tempo_evenness: float,
) -> float:
    """Weighted composite error score with bounded normalization.

    ``dynamic_jerkiness=None`` (no same-register neighbour, so not measured)
    counts as 0 at the usual weight: the note's error cost is what it would be
    with zero jerk.
    """
    timing_component = min(abs(signed_timing_error) / 120.0, 1.0)
    pitch_component = min(abs(pitch_mismatch_error) / 12.0, 1.0)
    duration_component = min(abs(duration_error) / max(reference_duration, 1.0), 1.0)
    tempo_component = min(max(1.0 - tempo_evenness, 0.0), 1.0)

    jerkiness_component = 0.0 if dynamic_jerkiness is None else min(dynamic_jerkiness, 1.0)
    return (
        (0.25 * timing_component)
        + (0.35 * pitch_component)
        + (0.10 * duration_component)
        + (0.15 * jerkiness_component)
        + (0.15 * tempo_component)
    )


def compute_togetherness_score(
    aligned_notes: list[AlignedNote],
    cluster_window_ms: float = 50.0,
) -> float:
    """Compute togetherness from cluster-level onset compactness.

    Unlike build_reference_clusters' window above, this one tolerates human
    performance timing imprecision within an already-established cluster
    (note.cluster_id), not chord-vs-not-a-chord detection -- keep it looser.
    """
    grouped: dict[tuple[str | None, int], list[AlignedNote]] = {}
    for note in aligned_notes:
        if note.cluster_id is None:
            continue
        grouped.setdefault((note.segment_id, note.cluster_id), []).append(note)

    per_note_scores: list[float] = []
    for cluster_notes in grouped.values():
        if len(cluster_notes) < 2:
            continue
        mean_onset = fmean(note.onset for note in cluster_notes)
        for note in cluster_notes:
            offset = abs(note.onset - mean_onset)
            score = max(0.0, 1.0 - (offset / max(cluster_window_ms, 1.0)))
            per_note_scores.append(score)

    if not per_note_scores:
        return 1.0
    return float(fmean(per_note_scores))


def compute_match_counts(
    performance_notes: list[AlignedNote],
    reference_notes: list[NoteEvent],
) -> dict[str, float]:
    """Classify performance notes against the reference note universe.

    A performance note with no ref_note_index is "extra" (played but not in
    the reference), unless it belongs to a written ornament; one with a ref_note_index but a nonzero pitch mismatch is
    "wrong"; otherwise it's "matched".

    The "attempted span" is every reference note whose onset lies between the
    smallest and largest onset among matched reference notes, inclusive. An
    unmatched reference note inside it is "missed"; one outside it is
    "unplayed" (the take started late or stopped early, which costs coverage
    but not accuracy).
    """
    matched_count = 0
    wrong_pitch_count = 0
    extra_count = 0
    ornament_note_count = 0
    matched_ref_indices: set[int] = set()

    for note in performance_notes:
        if note.ref_note_index is None:
            if note.ornament_ref_note_index is None:
                extra_count += 1
            else:
                ornament_note_count += 1
            continue
        matched_ref_indices.add(note.ref_note_index)
        if note.pitch_mismatch_error:
            wrong_pitch_count += 1
        else:
            matched_count += 1

    total_reference_notes = len(reference_notes)
    matched_ref_onsets = [
        reference_notes[idx].onset for idx in matched_ref_indices if 0 <= idx < total_reference_notes
    ]
    attempted_count = 0
    missed_count = 0
    if matched_ref_onsets:
        span_start = min(matched_ref_onsets)
        span_end = max(matched_ref_onsets)
        for idx, reference_note in enumerate(reference_notes):
            if span_start <= reference_note.onset <= span_end:
                attempted_count += 1
                if idx not in matched_ref_indices:
                    missed_count += 1
    unplayed_count = total_reference_notes - attempted_count
    percent_right_notes = 100.0 * matched_count / total_reference_notes if total_reference_notes else 0.0
    coverage_percent = 100.0 * attempted_count / total_reference_notes if total_reference_notes else 0.0

    return {
        "matched_count": float(matched_count),
        "wrong_pitch_count": float(wrong_pitch_count),
        "missed_count": float(missed_count),
        "extra_count": float(extra_count),
        "ornament_note_count": float(ornament_note_count),
        "percent_right_notes": round(percent_right_notes, 3),
        "reference_note_count": float(total_reference_notes),
        "attempted_reference_note_count": float(attempted_count),
        "unplayed_count": float(unplayed_count),
        "coverage_percent": round(coverage_percent, 3),
    }

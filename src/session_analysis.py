import concurrent.futures
from typing import Dict, List, Tuple

import numpy as np

from .common import get_logger
from .note import Note

logger = get_logger(__name__)
# --- Configuration (Can be placed in a config file or passed as argument) ---
# Default to 8 processes, or the number of CPU cores if fewer.
MAX_WORKERS = 8
PITCH_TOLERANCE_THRESHOLD = (
    0.85  # Average pitch deviation allowed per note (for L1 distance)
)
L1_WEIGHT = 0.3  # Weight for L1 distance in combined score (0.0-1.0)
EXACT_MATCH_WEIGHT = (
    0.7  # Weight for exact match ratio in combined score (0.0-1.0)
)
COMBINED_SCORE_THRESHOLD = (
    0.55  # Minimum combined score to accept a match (0.0-1.0)
)
SILENCE_TIME_THRESHOLD = (
    0.09  # Minimum time gap (seconds) to consider as silence boundary
)
MAX_EXPANSION_RATIO = (
    0.5  # Maximum expansion allowed as ratio of original span length (0.5 = 50%)
)
# --------------------------------------------------------------------------


def _scan_single_reference(
    ref_data: Dict, V_P: np.ndarray, P_len: int
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    Worker function to scan a single reference against the performance vector.
    Runs in a separate process.

    Simple, efficient algorithm: finds all positions where the reference matches
    the performance within the pitch tolerance threshold.
    """
    ref_id = ref_data["id"]
    ref_title = ref_data.get("title", f"Ref {ref_id}")

    if ref_data["feature_vector"] and type(ref_data["feature_vector"]) == str:
        V_R = np.array([int(p) for p in ref_data["feature_vector"].split(",")])
    else:
        V_R = np.array(
            ref_data["feature_vector"]
        )  # V_R is already a list of ints
    R_len = len(V_R)

    logger.debug(
        "[%s] Sliding window scan: Reference length=%d, Performance length=%d",
        ref_title,
        R_len,
        P_len,
    )

    if R_len == 0 or P_len < R_len:
        logger.debug(
            "[%s] Skipping: Reference empty or longer than performance",
            ref_title,
        )
        return ref_id, []  # Return empty spans if invalid

    spans = []
    matches_found = 0

    # Vectorized sliding window matching with weighted combination
    for i in range(P_len - R_len + 1):
        window = V_P[i : i + R_len]

        # Method 1: Count exact pitch matches (zero-valued entries in V_R - window)
        exact_matches = np.sum(V_R == window)
        exact_match_ratio = exact_matches / R_len

        # Method 2: Calculate normalized L1 distance score (0.0 = worst, 1.0 = perfect)
        l1_distance = np.sum(np.abs(V_R - window))
        avg_l1_distance = l1_distance / R_len if R_len > 0 else float("inf")

        # Normalize L1 to 0-1 score: perfect match (0 distance) = 1.0,
        # at threshold = 0.5, way above threshold approaches 0
        if avg_l1_distance <= PITCH_TOLERANCE_THRESHOLD:
            # Within threshold: linear scale from 0.5 to 1.0
            l1_score = 0.5 + 0.5 * (
                1.0 - avg_l1_distance / PITCH_TOLERANCE_THRESHOLD
            )
        else:
            # Above threshold: exponential decay
            excess = avg_l1_distance - PITCH_TOLERANCE_THRESHOLD
            l1_score = 0.5 * np.exp(-excess / PITCH_TOLERANCE_THRESHOLD)

        # Weighted combination: higher score = better match
        combined_score = (EXACT_MATCH_WEIGHT * exact_match_ratio) + (
            L1_WEIGHT * l1_score
        )

        # Accept match if combined score meets threshold
        if combined_score >= COMBINED_SCORE_THRESHOLD:
            # Match found: record as span (start_index, end_index)
            end_index = i + R_len - 1
            spans.append((i, end_index))
            matches_found += 1
            if matches_found <= 3:  # Log first few matches
                logger.debug(
                    "[%s] Match at position %d: score=%.3f (exact=%.3f, L1=%.3f)",
                    ref_title,
                    i,
                    combined_score,
                    exact_match_ratio,
                    l1_score,
                )

    logger.debug(
        "[%s] Sliding window scan complete: found %d match(es)",
        ref_title,
        len(spans),
    )
    return ref_id, spans


# --- Constants (Define these in your main script) ---
# PITCH_TOLERANCE_THRESHOLD must be redefined for this method.
# It now represents the maximum allowable L2 norm difference.
# A small value (e.g., 5-20) is usually a good starting point.
PITCH_TOLERANCE_THRESHOLD_HIST = 15
GAP_NOTE_THRESHOLD_HIST = 5


def _scan_single_reference_histogram(
    ref_data: Dict, V_P: np.ndarray, P_len: int
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    Worker function to scan a single reference against the performance vector
    using Pitch Histogram Comparison (L2 Norm).

    Args:
        ref_data: Dictionary containing 'id' and 'feature_vector' (pitch sequence).
        V_P: The performance pitch sequence vector (notes' MIDI pitch values).
        P_len: Length of V_P.

    Returns:
        Tuple of (ref_id, list of matching spans).
    """
    ref_id = ref_data["id"]

    # 1. Prepare Reference Vector (V_R) and Pitch Range
    if isinstance(ref_data.get("feature_vector"), str):
        V_R = np.array([int(p) for p in ref_data["feature_vector"].split(",")])
    else:
        V_R = np.array(ref_data["feature_vector"])

    R_len = len(V_R)

    if R_len == 0 or P_len < R_len:
        return ref_id, []

    # 2. Pre-calculate the Reference Histogram and Max Pitch Value
    # This captures the full octave information (e.g., 60=C4, 72=C5)
    all_pitches = np.concatenate([V_R, V_P])
    min_pitch = int(np.min(all_pitches))
    max_pitch = int(np.max(all_pitches))

    # The histogram bins will cover the entire range of pitches found in both.
    bins = np.arange(
        min_pitch, max_pitch + 2
    )  # +2 for one past the max and to make it inclusive

    # Calculate the normalized histogram for the reference
    H_R, _ = np.histogram(V_R, bins=bins, density=True)

    # --- Optimized Sliding Window and Scoring ---

    scores = []

    # Calculate the L2 distance (Euclidean Norm) for every possible starting position
    # The window size is fixed to the reference length for direct comparison.
    for i in range(P_len - R_len + 1):
        window = V_P[i : i + R_len]

        # Calculate histogram for the current window
        H_W, _ = np.histogram(window, bins=bins, density=True)

        # L2 Distance (Euclidean Norm)
        # distance = sqrt(sum((H_R - H_W)^2))
        l2_distance = np.linalg.norm(H_R - H_W)
        scores.append((i, l2_distance))

    # --- Identify and Group Spans (Uses the L2 Norm as the score) ---
    current_spans = []
    current_start_index = -1
    last_match_index = -1

    for start_index, score in scores:
        end_index = start_index + R_len - 1

        # Match Found: score is BELOW the threshold
        if score <= PITCH_TOLERANCE_THRESHOLD_HIST:
            if current_start_index == -1:
                # Start of a new span
                current_start_index = start_index

            # Update the last matched point
            last_match_index = end_index

        elif current_start_index != -1:
            # Mismatch occurred, check gap to end the current span
            gap_size = start_index - (last_match_index + 1)

            if gap_size >= GAP_NOTE_THRESHOLD_HIST:
                # Gap is large enough to finalize the previous span
                current_spans.append((current_start_index, last_match_index))

                # Reset
                current_start_index = -1
                last_match_index = -1

    # Finalize the Last Span
    if current_start_index != -1:
        current_spans.append((current_start_index, last_match_index))

    return ref_id, current_spans


# --- Constants ---
# How many notes ahead we look for the next correct note before giving up.
# If you play messy (lots of wrong notes in between), increase this.
SEARCH_LOOKAHEAD = 5
SEARCH_LOOKBEHIND = 5

# Minimum percentage of the reference notes that must be found to count as a match.
# 1.0 = You must play every single note in the reference.
# 0.8 = You can skip/miss 20% of the notes and still match.
MATCH_COMPLETENESS_THRESHOLD = 0.7


def _scan_single_reference_sequential(
    ref_data: Dict, V_P: np.ndarray, P_len: int
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    Scans for a reference using a Fuzzy Sequential Search.
    Enforces order but allows for insertions (wrong notes) and tempo variation.
    """
    ref_id = ref_data["id"]
    ref_title = ref_data.get("title", f"Ref {ref_id}")

    # 1. Parse Reference Vector
    if isinstance(ref_data.get("feature_vector"), str):
        V_R = np.array([int(p) for p in ref_data["feature_vector"].split(",")])
    else:
        V_R = np.array(ref_data["feature_vector"])

    R_len = len(V_R)
    logger.debug(
        "[%s] Starting scan: Reference length=%d, Performance length=%d",
        ref_title,
        R_len,
        P_len,
    )

    if R_len == 0 or P_len < R_len:
        logger.debug(
            "[%s] Skipping: Reference empty or longer than performance",
            ref_title,
        )
        return ref_id, []

    matches = []

    # P_idx is our cursor in the Performance (V_P)
    P_idx = 0
    search_attempts = 0

    logger.debug(
        "[%s] Reference first 10 pitches: %s", ref_title, V_R[:10].tolist()
    )
    logger.debug(
        "[%s] Performance first 50 pitches: %s", ref_title, V_P[:50].tolist()
    )

    while P_idx < P_len:
        search_attempts += 1
        # Optimization: Fast-forward to find the START note of the reference
        # We search in V_P starting from current P_idx
        start_note = V_R[0]

        # Look for the first note of the reference in the remaining performance
        # np.where returns indices relative to the slice, so we add P_idx back
        potential_starts = np.where(V_P[P_idx:] == start_note)[0]

        if len(potential_starts) == 0:
            logger.debug(
                "[%s] No more start notes (pitch %d) found after position %d/%d",
                ref_title,
                start_note,
                P_idx,
                P_len,
            )
            break  # Reference start note never appears again

        if search_attempts <= 5:  # Log first few attempts
            logger.debug(
                "[%s] Found %d potential start(s) at position %d (pitch %d)",
                ref_title,
                len(potential_starts),
                P_idx,
                start_note,
            )

        # Move our global cursor to the first found instance of the start note
        current_p_idx = P_idx + potential_starts[0]

        # --- Attempt to Match the Sequence ---
        match_start_index = current_p_idx
        match_end_index = -1

        r_cursor = 1  # We already found V_R[0], so we start looking for V_R[1]
        p_cursor = (
            current_p_idx + 1
        )  # Start searching performance from the next note

        notes_matched = 1
        notes_skipped = 0
        max_notes_to_log = 20  # Log details for first N notes

        if search_attempts <= 3:  # Log details for first few attempts
            logger.debug(
                "[%s] Starting match attempt %d at perf index %d (pitch %d)",
                ref_title,
                search_attempts,
                current_p_idx,
                start_note,
            )

        while r_cursor < R_len and p_cursor < P_len:
            target_note = V_R[r_cursor]

            # Define the search window in the performance (from p_cursor -LOOKBEHIND to p_cursor + LOOKAHEAD)
            window_start = max(p_cursor - SEARCH_LOOKBEHIND, 0)
            window_end = min(p_cursor + SEARCH_LOOKAHEAD, P_len)
            search_window = V_P[window_start:window_end]

            # Check if target_note exists in this small window
            found_indices = np.where(search_window == target_note)[0]

            if len(found_indices) > 0:
                # FOUND IT!
                # Jump the performance cursor to just after this found note
                offset = found_indices[0]
                p_cursor = p_cursor + offset + 1
                r_cursor += 1
                notes_matched += 1
                match_end_index = p_cursor - 1  # Update the end of the match

                if search_attempts <= 3 and notes_matched <= max_notes_to_log:
                    logger.debug(
                        "[%s]   ✓ Matched note %d/%d (pitch %d) at perf index %d",
                        ref_title,
                        notes_matched,
                        R_len,
                        target_note,
                        match_end_index,
                    )
            else:
                # NOT FOUND within lookahead.
                # This might be a missing note in your playing.
                # We skip the reference note (give up on it) and try to find the NEXT reference note.
                notes_skipped += 1
                if search_attempts <= 3 and r_cursor <= max_notes_to_log:
                    logger.debug(
                        "[%s]   ✗ Skipped note %d/%d (pitch %d) - not found in window [%d:%d]",
                        ref_title,
                        r_cursor,
                        R_len,
                        target_note,
                        p_cursor,
                        window_end,
                    )
                    logger.debug(
                        "[%s]     Window pitches: %s",
                        ref_title,
                        search_window.tolist(),
                    )
                r_cursor += 1
                # We do NOT advance p_cursor substantially, essentially "waiting"
                # for the sequence to pick back up, but we prevent infinite loops.
                # (Optional: advance p_cursor by 1 to keep moving forward)
                # p_cursor += 0

        # --- Evaluate the Candidate Span ---
        match_percentage = notes_matched / R_len

        # Calculate span length (number of performance notes in the span)
        span_length = (
            match_end_index - match_start_index + 1
            if match_end_index >= match_start_index
            else 0
        )
        max_span_length = int(1.8 * R_len)

        logger.debug(
            "[%s] Match attempt %d: matched %d/%d notes (%.1f%%), skipped %d, span_length=%d (max=%d), threshold=%.1f%%",
            ref_title,
            search_attempts,
            notes_matched,
            R_len,
            match_percentage * 100,
            notes_skipped,
            span_length,
            max_span_length,
            MATCH_COMPLETENESS_THRESHOLD * 100,
        )

        # Check both match percentage and span length constraints
        if (
            match_percentage >= MATCH_COMPLETENESS_THRESHOLD
            and span_length <= max_span_length
        ):
            # Valid Match
            matches.append((int(match_start_index), int(match_end_index)))
            logger.debug(
                "[%s] ✓ VALID MATCH: span [%d:%d], matched %d/%d notes (%.1f%%), span_length=%d",
                ref_title,
                match_start_index,
                match_end_index,
                notes_matched,
                R_len,
                match_percentage * 100,
                span_length,
            )
            # Move main P_idx past this match to avoid overlapping detection of the same notes
            P_idx = match_end_index + 1
        else:
            # Failed Match
            # We found the start, but the rest didn't follow or span is too long.
            if search_attempts <= 5:
                if match_percentage < MATCH_COMPLETENESS_THRESHOLD:
                    logger.debug(
                        "[%s] ✗ Failed match: only %.1f%% matched (need %.1f%%)",
                        ref_title,
                        match_percentage * 100,
                        MATCH_COMPLETENESS_THRESHOLD * 100,
                    )
                elif span_length > max_span_length:
                    logger.debug(
                        "[%s] ✗ Failed match: span too long (%d > %d)",
                        ref_title,
                        span_length,
                        max_span_length,
                    )
            # Advance P_idx by 1 so we can look for a new start note immediately after
            P_idx = match_start_index + 1

    logger.debug(
        "[%s] Scan complete: found %d match(es) after %d search attempts",
        ref_title,
        len(matches),
        search_attempts,
    )
    return ref_id, matches




def refine_spans_with_dtw_selection(
    spans: List[Tuple[int, int]],
    performance_notes: List[Note],
    reference_notes: List[Note],
    dtw_weights: Dict[str, float] = None,
    use_progressive_expansion: bool = True,
) -> List[Tuple[int, int]]:
    """
    Refines detected spans by generating multiple candidate refinements and selecting
    the one with the lowest DTW error against the full reference.

    Args:
        spans: List of (start_idx, end_idx) tuples representing detected spans
        performance_notes: Full list of performance notes
        reference_notes: Full reference notes to align against
        dtw_weights: Optional DTW weights dictionary
        use_progressive_expansion: This parameter is kept for backward compatibility but is no longer used.

    Returns:
        List of refined (start_idx, end_idx) tuples (currently returns original spans)
    """
    if not spans or not performance_notes or not reference_notes:
        return spans

    refined_spans = []
    perf_len = len(performance_notes)

    for start_idx, end_idx in spans:
        # Validate indices
        if start_idx < 0 or end_idx >= perf_len or start_idx > end_idx:
            continue

        # Return original spans without refinement
        refined_spans.append((start_idx, end_idx))

    return refined_spans


def refine_spans_with_silence(
    spans: List[Tuple[int, int]], performance_notes: List[Note]
) -> List[Tuple[int, int]]:
    """
    Refines detected spans by expanding them backward and forward until silence boundaries.

    For each span, expands the boundaries until encountering a time gap that exceeds
    SILENCE_TIME_THRESHOLD, indicating a silence boundary. However, expansion is limited
    to MAX_EXPANSION_RATIO times the original span length in each direction.

    Args:
        spans: List of (start_idx, end_idx) tuples representing detected spans
        performance_notes: Full list of performance notes with timing information

    Returns:
        List of refined (start_idx, end_idx) tuples with expanded boundaries
    """
    if not spans or not performance_notes:
        return spans

    refined_spans = []
    perf_len = len(
        performance_notes
    )  # TODO: do not use this to bound search space, instead use next start index (need to sort the spans!)

    for start_idx, end_idx in spans:
        # Validate indices
        if start_idx < 0 or end_idx >= perf_len or start_idx > end_idx:
            continue

        original_length = end_idx - start_idx + 1
        max_expansion_notes = int(original_length * MAX_EXPANSION_RATIO)

        refined_start = start_idx
        refined_end = end_idx

        # Expand backward: check time gap between previous note and current span start
        expansion_backward = 0
        while refined_start > 0:
            # Check if expansion would exceed the limit
            if expansion_backward >= max_expansion_notes:
                break

            prev_note_end = performance_notes[refined_start - 1].end_time
            current_note_start = performance_notes[refined_start].start_time
            time_gap = current_note_start - prev_note_end

            if time_gap > SILENCE_TIME_THRESHOLD:
                # Found silence boundary, stop expanding backward
                break
            else:
                # No silence, expand backward
                refined_start -= 1
                expansion_backward += 1

        # Expand forward: check time gap between current span end and next note
        # TODO: do not use perf_len to bound search space, instead use next end index (need to sort the spans!)
        expansion_forward = 0
        while refined_end < perf_len - 1:
            # Check if expansion would exceed the limit
            if expansion_forward >= max_expansion_notes:
                break

            current_note_end = performance_notes[refined_end].end_time
            next_note_start = performance_notes[refined_end + 1].start_time
            time_gap = next_note_start - current_note_end

            if time_gap > SILENCE_TIME_THRESHOLD:
                # Found silence boundary, stop expanding forward
                break
            else:
                # No silence, expand forward
                refined_end += 1
                expansion_forward += 1

        refined_spans.append((refined_start, refined_end))

    return refined_spans


def analyze_unclassified_spans(
    all_spans: Dict[int, List[Tuple[int, int]]],
    performance_notes: List[Note],
    reference_library: List[Dict],
) -> Dict[int, List[Tuple[int, int]]]:
    """
    Analyzes unclassified spans (gaps between detected spans) to find partial matches.

    This is a placeholder for future implementation. Will analyze the performance regions
    that are not yet classified as matches to find partial matches using a different
    algorithm (e.g., more lenient thresholds, DTW, or histogram matching).

    Args:
        all_spans: Dictionary mapping ref_id to list of detected spans (start_idx, end_idx)
        performance_notes: Full list of performance notes
        reference_library: List of reference dictionaries with 'id' and 'feature_vector'

    Returns:
        Dictionary mapping ref_id to list of additional partial match spans
    """
    # TODO: Implement partial match analysis for unclassified spans
    # Strategy:
    # 1. Identify gaps between classified spans
    # 2. For each gap, try matching against all references using a more lenient algorithm
    # 3. Return additional partial matches found in unclassified regions
    return {}


def scan_performance(
    performance_notes: List[Note],
    reference_library: List[Dict],
    max_workers: int = MAX_WORKERS,
    use_dtw_refinement: bool = True,
    dtw_weights: Dict[str, float] = None,
    use_progressive_expansion: bool = True,
) -> Dict[int, List[Tuple[int, int]]]:
    """
    Scans a long performance against all references using multi-processing
    for parallel execution.

    Args:
        performance_notes: Full list of performance notes
        reference_library: List of reference dictionaries with 'id', 'feature_vector', and 'filename'
        max_workers: Maximum number of parallel workers
        use_dtw_refinement: If True, use DTW-based candidate selection for refinement
        dtw_weights: Optional DTW weights dictionary for refinement

    Returns:
        Dictionary mapping ref_id to list of refined (start_idx, end_idx) spans
    """
    from .load_midi import load_midi_notes

    # 1. Prepare Performance Feature Vector (V_P)
    V_P = np.array([n.pitch for n in performance_notes])
    P_len = len(V_P)

    # Use the process pool to run scans in parallel
    all_spans = {}

    # Calculate effective max workers (don't exceed the number of references)
    effective_workers = min(max_workers, len(reference_library))

    (
        "Starting parallel scan with %d processes against %d references...",
        effective_workers,
        len(reference_library),
    )
    logger.debug("Performance vector length: %d notes", P_len)

    # Use ProcessPoolExecutor for CPU-bound tasks (the NumPy calculations)
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=effective_workers
    ) as executor:
        # Submit each reference scan as a separate job
        # `executor.submit` takes the function and its arguments
        futures = {
            executor.submit(
                _scan_single_reference_sequential, ref_data, V_P, P_len
            ): ref_data["id"]
            for ref_data in reference_library
        }

        # Gather results as they complete
        for future in concurrent.futures.as_completed(futures):
            try:
                ref_id, spans = future.result()
                all_spans[ref_id] = spans
                ref_info = next(
                    (r for r in reference_library if r["id"] == ref_id), None
                )
                ref_title = (
                    ref_info.get("title", f"Ref {ref_id}")
                    if ref_info
                    else f"Ref {ref_id}"
                )
                if spans:
                    logger.info("[%s] Found %d span(s)", ref_title, len(spans))
                else:
                    logger.debug("[%s] No spans found", ref_title)
            except (ValueError, IndexError, RuntimeError) as exc:
                ref_id = futures.get(future, "unknown")
                logger.warning(
                    "Reference ID %s generated an exception: %s", ref_id, exc
                )

    # Stage 2: Refine spans
    print("Refining detected spans with silence boundary expansion...")
    refined_spans_dict = {}
    for ref_id, spans in all_spans.items():
        if spans:
            refined_spans = refine_spans_with_silence(
                spans, performance_notes
            )
            refined_spans_dict[ref_id] = refined_spans
        else:
            refined_spans_dict[ref_id] = spans

    return refined_spans_dict

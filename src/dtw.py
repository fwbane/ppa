from typing import Dict, List, Tuple

import numpy as np

from .common import get_logger
from .note import Note

logger = get_logger(__name__)


def calculate_midi_dtw_score(
    reference_notes: List[Note],
    performance_notes: List[Note],
    weights: Dict[str, float] = None,
    window: int = 500,  # Look ahead/behind 500 notes max.
    sakoe_chiba_band: float = None,  # Sakoe-Chiba band width as fraction of sequence length (e.g., 0.15 = 15%)
) -> Tuple[float, np.ndarray]:
    """
    Calculates alignment using DTW with a window constraint for efficiency and
    a Sakoe-Chiba band to constrain the warping path.

    Args:
        reference_notes: List of reference Note objects
        performance_notes: List of performance Note objects
        weights: Dictionary of feature weights for distance calculation
        window: Maximum look-ahead/behind in notes (performance optimization)
        sakoe_chiba_band: Sakoe-Chiba band width as fraction of sequence length.
                         If None, defaults to 15% of max(N, M).
                         Constrains warping path to stay within diagonal band.

    Returns:
        Tuple of (alignment_score, alignment_path) where path is array of (ref_idx, perf_idx) pairs
    """
    N = len(reference_notes)
    M = len(performance_notes)

    if weights is None:
        weights = {
            "pitch_mismatch": 5.0,
            "timing_mismatch": 1.0,
            "duration_mismatch": 0.5,
            "velocity_mismatch": 0.1,
            "gap_penalty": 20.0,
        }

    # CRITICAL: Normalize performance timing by subtracting the first note's start_time
    # This prevents DTW cost from increasing monotonically with absolute time position
    # We compare relative timing within the segment, not absolute timing
    perf_time_offset = 0.0
    if M > 0 and performance_notes[0] is not None:
        perf_time_offset = performance_notes[0].start_time

    # Also normalize reference timing for consistency (in case reference has offset)
    ref_time_offset = 0.0
    if N > 0 and reference_notes[0] is not None:
        ref_time_offset = reference_notes[0].start_time

    # Calculate Sakoe-Chiba band width
    # Make it more lenient by default - only apply if explicitly requested
    # This prevents the band from being too restrictive and causing inf costs
    if sakoe_chiba_band is None:
        # Default to None (no band constraint) - only apply band if user explicitly sets it
        # This maintains backward compatibility and prevents regression
        sakoe_chiba_band = None

    # Apply Sakoe-Chiba band only if explicitly requested
    if sakoe_chiba_band is not None:
        # Convert band fraction to absolute number of steps
        # The band allows deviation from diagonal: |i - j| <= r * max(N, M)
        max_seq_len = max(N, M)
        requested_band_width = int(sakoe_chiba_band * max_seq_len)

        # CRITICAL: Ensure band is wide enough to reach the final cell (N, M)
        # The final cell requires |N - M| <= band_width
        min_band_for_final = abs(N - M)

        # Ensure band is at least 1, wide enough to reach final cell, and doesn't exceed sequence lengths
        # We use the maximum of: requested width, minimum needed for final cell, and 1
        band_width = max(
            1, min_band_for_final, min(requested_band_width, N, M)
        )

        # Log if we had to expand the band beyond the requested width
        if band_width > requested_band_width:
            logger.debug(
                "Sakoe-Chiba band expanded from %d to %d to reach final cell (N=%d, M=%d, diff=%d)",
                requested_band_width,
                band_width,
                N,
                M,
                min_band_for_final,
            )
    else:
        # No band constraint - use a very large band (effectively no constraint)
        band_width = max(N, M) + 1

    # Initialize Cost Matrix with infinity
    C = np.full((N + 1, M + 1), np.inf)
    C[0, 0] = 0.0

    # Initialize first row/col with gap penalties (limited by window)
    # Note: We don't restrict by band here to ensure we can always reach the final cell
    w = max(window, abs(N - M))  # Ensure window covers size difference

    for i in range(1, N + 1):
        if i <= w:
            C[i, 0] = i * weights["gap_penalty"]

    for j in range(1, M + 1):
        if j <= w:
            C[0, j] = j * weights["gap_penalty"]

    # --- Main DTW Loop with Sakoe-Chiba Band Constraint ---
    for i in range(1, N + 1):
        # Calculate window bounds for j (performance optimization)
        start_j = max(1, i - w)
        end_j = min(M + 1, i + w + 1)

        # Apply Sakoe-Chiba band constraint: |i - j| <= band_width
        # This constrains the warping path to stay near the diagonal
        band_start_j = max(start_j, i - band_width)
        band_end_j = min(end_j, i + band_width + 1)

        for j in range(band_start_j, band_end_j):
            # Double-check Sakoe-Chiba constraint (should already be satisfied by loop bounds)
            if abs(i - j) > band_width:
                continue

            ref = reference_notes[i - 1]
            perf = performance_notes[j - 1]

            # Normalize timing by subtracting the offset of the first note
            # This ensures we compare relative timing, not absolute timing
            ref_start_normalized = ref.start_time - ref_time_offset
            perf_start_normalized = perf.start_time - perf_time_offset

            # Calculate Feature Distance
            # We calculate this inline for performance optimization in Python
            dist = (
                abs(ref.pitch - perf.pitch) * weights["pitch_mismatch"]
                + abs(ref_start_normalized - perf_start_normalized)
                * weights["timing_mismatch"]
                + abs(ref.duration - perf.duration)
                * weights["duration_mismatch"]
                + abs(ref.velocity - perf.velocity)
                * weights["velocity_mismatch"]
            )

            # Accumulate Cost - only consider neighbors within Sakoe-Chiba band
            neighbors = []

            # Match: (i-1, j-1) - check if within band
            if abs((i - 1) - (j - 1)) <= band_width:
                neighbors.append(C[i - 1, j - 1])

            # Deletion: (i-1, j) - check if within band
            if abs((i - 1) - j) <= band_width:
                neighbors.append(C[i - 1, j] + weights["gap_penalty"])

            # Insertion: (i, j-1) - check if within band
            if abs(i - (j - 1)) <= band_width:
                neighbors.append(C[i, j - 1] + weights["gap_penalty"])

            if neighbors:
                C[i, j] = dist + min(neighbors)
            else:
                # No valid neighbors within band - this shouldn't happen with proper bounds
                C[i, j] = np.inf

    # --- Traceback with Sakoe-Chiba Band Constraint ---
    # First, verify that the final cell is reachable
    if C[N, M] == np.inf:
        # If final cell is unreachable, try to find the best reachable cell near it
        logger.warning(
            "Final cell (N=%d, M=%d) unreachable with band_width=%d. Searching for best alternative.",
            N,
            M,
            band_width,
        )

        # Find the best cell near the final cell that is reachable
        best_score = np.inf
        best_i, best_j = N, M

        # Search in a small region around (N, M)
        search_range = min(10, N, M)  # Search up to 10 cells away
        for di in range(-search_range, search_range + 1):
            for dj in range(-search_range, search_range + 1):
                i_candidate = N + di
                j_candidate = M + dj
                if (
                    0 <= i_candidate <= N
                    and 0 <= j_candidate <= M
                    and abs(i_candidate - j_candidate) <= band_width
                    and C[i_candidate, j_candidate] < best_score
                ):
                    best_score = C[i_candidate, j_candidate]
                    best_i, best_j = i_candidate, j_candidate

        if best_score == np.inf:
            logger.error(
                "No reachable path found with Sakoe-Chiba band constraint"
            )
            return np.inf, np.array([(-1, -1)])

        # Use the best reachable cell
        i, j = best_i, best_j
        final_score = best_score
    else:
        i, j = N, M
        final_score = C[N, M]

    path = []
    while i > 0 or j > 0:
        path.append((i - 1, j - 1))

        if i == 0:
            j -= 1
            continue
        if j == 0:
            i -= 1
            continue

        # Look at valid neighbors only, respecting Sakoe-Chiba band
        neighbors = []

        # Match: (i-1, j-1)
        if abs((i - 1) - (j - 1)) <= band_width and C[i - 1, j - 1] < np.inf:
            neighbors.append((C[i - 1, j - 1], (i - 1, j - 1)))

        # Deletion: (i-1, j)
        if abs((i - 1) - j) <= band_width and C[i - 1, j] < np.inf:
            neighbors.append(
                (C[i - 1, j] + weights["gap_penalty"], (i - 1, j))
            )

        # Insertion: (i, j-1)
        if abs(i - (j - 1)) <= band_width and C[i, j - 1] < np.inf:
            neighbors.append(
                (C[i, j - 1] + weights["gap_penalty"], (i, j - 1))
            )

        if not neighbors:
            # Fallback: if no neighbors in band, try without band constraint as last resort
            logger.debug(
                "No neighbors in band at (%d, %d), trying without band constraint",
                i,
                j,
            )
            neighbors = []
            if i > 0 and j > 0 and C[i - 1, j - 1] < np.inf:
                neighbors.append((C[i - 1, j - 1], (i - 1, j - 1)))
            if i > 0 and C[i - 1, j] < np.inf:
                neighbors.append(
                    (C[i - 1, j] + weights["gap_penalty"], (i - 1, j))
                )
            if j > 0 and C[i, j - 1] < np.inf:
                neighbors.append(
                    (C[i, j - 1] + weights["gap_penalty"], (i, j - 1))
                )

            if not neighbors:
                logger.warning(
                    "No valid neighbors in traceback at (%d, %d)", i, j
                )
                break

        # Choose neighbor with minimum cost
        _, (i, j) = min(neighbors, key=lambda x: x[0])

    path.reverse()
    return final_score, np.array(path)

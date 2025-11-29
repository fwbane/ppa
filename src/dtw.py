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
) -> Tuple[float, np.ndarray]:
    """
    Calculates alignment using DTW with a window constraint for efficiency and
    musical sanity.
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

    # Initialize Cost Matrix with infinity
    C = np.full((N + 1, M + 1), np.inf)
    C[0, 0] = 0.0

    # Initialize first row/col with gap penalties (limited by window)
    w = max(window, abs(N - M))  # Ensure window covers size difference

    for i in range(1, N + 1):
        if i <= w:
            C[i, 0] = i * weights["gap_penalty"]

    for j in range(1, M + 1):
        if j <= w:
            C[0, j] = j * weights["gap_penalty"]

    # --- Main DTW Loop ---
    for i in range(1, N + 1):
        # Calculate window bounds for j
        start_j = max(1, i - w)
        end_j = min(M + 1, i + w + 1)

        for j in range(start_j, end_j):
            ref = reference_notes[i - 1]
            perf = performance_notes[j - 1]

            # Calculate Feature Distance
            # We calculate this inline for performance optimization in Python
            dist = (
                abs(ref.pitch - perf.pitch) * weights["pitch_mismatch"]
                + abs(ref.start_time - perf.start_time)
                * weights["timing_mismatch"]
                + abs(ref.duration - perf.duration)
                * weights["duration_mismatch"]
                + abs(ref.velocity - perf.velocity)
                * weights["velocity_mismatch"]
            )

            # Accumulate Cost
            C[i, j] = dist + min(
                C[i - 1, j] + weights["gap_penalty"],  # Deletion (Missed)
                C[i, j - 1] + weights["gap_penalty"],  # Insertion (Additional)
                C[i - 1, j - 1],  # Match
            )

    # --- Traceback ---
    path = []
    i, j = N, M

    while i > 0 or j > 0:
        path.append((i - 1, j - 1))

        if i == 0:
            j -= 1
            continue
        if j == 0:
            i -= 1
            continue

        # Look at valid neighbors only
        score_match = C[i - 1, j - 1]

        # Check window bounds for neighbors to avoid reading 'inf' incorrectly
        # (Simplified logic: if out of window, cost is inf, so min() ignores it)
        score_del = C[i - 1, j]
        score_ins = C[i, j - 1]

        min_score = min(score_match, score_del, score_ins)

        if min_score == score_match:
            i, j = i - 1, j - 1
        elif min_score == score_del:
            i -= 1
        else:
            j -= 1

    path.reverse()
    return C[N, M], np.array(path)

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

    # Calculate Sakoe-Chiba band width
    if sakoe_chiba_band is None:
        # Default to 15% of the longer sequence
        sakoe_chiba_band = 0.25
    
    # Convert band fraction to absolute number of steps
    # The band allows deviation from diagonal: |i - j| <= r * max(N, M)
    max_seq_len = max(N, M)
    band_width = int(sakoe_chiba_band * max_seq_len)
    
    # Ensure band is at least 1 and doesn't exceed sequence lengths
    band_width = max(1, min(band_width, N, M))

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

        # Look at valid neighbors only, respecting Sakoe-Chiba band
        neighbors = []
        
        # Match: (i-1, j-1)
        if abs((i - 1) - (j - 1)) <= band_width and C[i - 1, j - 1] < np.inf:
            neighbors.append((C[i - 1, j - 1], (i - 1, j - 1)))
        
        # Deletion: (i-1, j)
        if abs((i - 1) - j) <= band_width and C[i - 1, j] < np.inf:
            neighbors.append((C[i - 1, j] + weights["gap_penalty"], (i - 1, j)))
        
        # Insertion: (i, j-1)
        if abs(i - (j - 1)) <= band_width and C[i, j - 1] < np.inf:
            neighbors.append((C[i, j - 1] + weights["gap_penalty"], (i, j - 1)))

        if not neighbors:
            # Fallback: should not happen, but handle gracefully
            logger.warning("No valid neighbors in traceback at (%d, %d)", i, j)
            break

        # Choose neighbor with minimum cost
        min_score, (i, j) = min(neighbors, key=lambda x: x[0])

    path.reverse()
    return C[N, M], np.array(path)

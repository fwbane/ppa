import numpy as np
from scipy.spatial.distance import cdist # For generic distance calculation
from scipy.interpolate import interp1d    # For potential time-series alignment if needed

def calculate_midi_dtw_score(reference_notes: list[tuple[int, float, float, int]],
                              performance_notes: list[tuple[int, float, float, int]],
                              weights: dict = None) -> tuple[float, np.ndarray]:
    """
    Calculates the alignment score between a reference and a performance using DTW.

    Args:
        reference_notes: List of (pitch, start_time, end_time, velocity) for the reference.
        performance_notes: List of (pitch, start_time, end_time, velocity) for the performance.
        weights: Dictionary of weights for different cost components.

    Returns:
        A tuple: (alignment_score, alignment_path)
    """

    # --- 1. Define Default Weights ---
    # These are crucial for tuning the sensitivity of the alignment.
    if weights is None:
        weights = {
            'pitch_mismatch': 5.0,     # High cost for wrong note (Wrong Note)
            'timing_mismatch': 1.0,    # Cost for early/late note
            'duration_mismatch': 0.5,  # Cost for too short/too long note
            'velocity_mismatch': 0.1,  # Cost for dynamic deviation
            'gap_penalty': 20.0        # High cost for missed/additional note (Missed/Additional Note)
        }
    
    # --- 2. Custom Cost Matrix (Distance) Calculation ---
    def note_event_distance(ref_note, perf_note):
        # Unpack note features
        ref_p, ref_start, ref_end, ref_v = ref_note.pitch, ref_note.start_time, ref_note.end_time, ref_note.velocity
        perf_p, perf_start, perf_end, perf_v = perf_note.pitch, perf_note.start_time, perf_note.end_time, perf_note.velocity
        # A. Pitch Mismatch Cost (Wrong Note)
        pitch_cost = abs(ref_p - perf_p) * weights['pitch_mismatch']
        # B. Timing Mismatch Cost (Late/Early Note)
        # Use the start time difference as the primary timing error
        timing_cost = abs(ref_start - perf_start) * weights['timing_mismatch']
        # C. Duration Mismatch Cost (Too Short/Too Long Note)
        duration_cost = abs(ref_note.duration - perf_note.duration) * weights['duration_mismatch']
        # D. Velocity Mismatch Cost (Dynamics)
        velocity_cost = abs(ref_v - perf_v) * weights['velocity_mismatch']
        # E. Total Cost for matching one note to another
        match_cost = pitch_cost + timing_cost + duration_cost + velocity_cost
        return match_cost

    # Initialize Cost Matrix (C)
    # The matrix size is (len(ref) + 1) x (len(perf) + 1) for the DTW accumulation
    C = np.full((len(reference_notes) + 1, len(performance_notes) + 1), np.inf)
    
    # --- 3. DTW Accumulation (Gap Penalties and Matching) ---
    C[0, 0] = 0.0
    
    # Fill in the first row (reference gaps / all performance notes are insertions)
    for j in range(1, len(performance_notes) + 1):
        C[0, j] = C[0, j-1] + weights['gap_penalty'] # Insertion cost (Additional Note)

    # Fill in the first column (performance gaps / all reference notes are deletions)
    for i in range(1, len(reference_notes) + 1):
        C[i, 0] = C[i-1, 0] + weights['gap_penalty'] # Deletion cost (Missed Note)

    # Fill in the rest of the matrix
    for i in range(1, len(reference_notes) + 1):
        for j in range(1, len(performance_notes) + 1):
            # Calculate the direct match cost
            match_cost = note_event_distance(reference_notes[i-1], performance_notes[j-1])            
            # DTW recurrence relation:
            # C[i, j] = Cost(i, j) + min(C[i-1, j], C[i, j-1], C[i-1, j-1])
            C[i, j] = match_cost + min(
                C[i-1, j] + weights['gap_penalty'],      # Missed note in performance (Deletion)
                C[i, j-1] + weights['gap_penalty'],      # Additional note in performance (Insertion)
                C[i-1, j-1]                              # Matched note (Substitution)
            )

    # --- 4. Traceback to Find Alignment Path ---
    # The path is needed to link specific notes for visualization
    i, j = len(reference_notes), len(performance_notes)
    path = []
    
    while i > 0 or j > 0:
        path.append((i-1, j-1)) # The indices of the notes (i-1 for ref, j-1 for perf)
        # Base case for first row/column
        if i == 0:
            j -= 1
            continue
        if j == 0:
            i -= 1
            continue
        # Find the minimum from the three neighbors
        # Note: Weights are already included in the C matrix values
        min_cost = min(C[i-1, j], C[i, j-1], C[i-1, j-1])
        if min_cost == C[i-1, j-1]: # Diagonal (Match/Substitution)
            i -= 1
            j -= 1
        elif min_cost == C[i-1, j]: # Up (Deletion/Missed Note)
            i -= 1
        else: # min_cost == C[i, j-1]: # Left (Insertion/Additional Note)
            j -= 1

    # The path is traced backwards, so reverse it
    path.reverse()
    
    # The final alignment score is the bottom-right corner of the matrix
    alignment_score = C[-1, -1]
    
    return alignment_score, np.array(path)
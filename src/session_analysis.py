import numpy as np
import concurrent.futures
from typing import List, Dict, Tuple
from .note import Note
from .common import get_logger
logger = get_logger(__name__)
# --- Configuration (Can be placed in a config file or passed as argument) ---
# Default to 8 processes, or the number of CPU cores if fewer.
MAX_WORKERS = 8 
PITCH_TOLERANCE_THRESHOLD = 0.85  # Average pitch deviation allowed per note (for L1 distance)
L1_WEIGHT = 0.3                   # Weight for L1 distance in combined score (0.0-1.0)
EXACT_MATCH_WEIGHT = 0.7          # Weight for exact match ratio in combined score (0.0-1.0)
COMBINED_SCORE_THRESHOLD = 0.55   # Minimum combined score to accept a match (0.0-1.0)
# --------------------------------------------------------------------------

def _scan_single_reference(
    ref_data: Dict, 
    V_P: np.ndarray, 
    P_len: int
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    Worker function to scan a single reference against the performance vector.
    Runs in a separate process.
    
    Simple, efficient algorithm: finds all positions where the reference matches
    the performance within the pitch tolerance threshold.
    """
    ref_id = ref_data['id']
    if ref_data['feature_vector'] and type(ref_data['feature_vector']) == str:
        V_R = np.array([int(p) for p in ref_data['feature_vector'].split(',')])
    else:
        V_R = np.array(ref_data['feature_vector']) # V_R is already a list of ints
    R_len = len(V_R)

    if R_len == 0 or P_len < R_len:
        return ref_id, [] # Return empty spans if invalid

    spans = []
    
    # Vectorized sliding window matching with weighted combination
    for i in range(P_len - R_len + 1):
        window = V_P[i:i + R_len]
        
        # Method 1: Count exact pitch matches (zero-valued entries in V_R - window)
        exact_matches = np.sum(V_R == window)
        exact_match_ratio = exact_matches / R_len
        
        # Method 2: Calculate normalized L1 distance score (0.0 = worst, 1.0 = perfect)
        l1_distance = np.sum(np.abs(V_R - window))
        avg_l1_distance = l1_distance / R_len if R_len > 0 else float('inf')
        
        # Normalize L1 to 0-1 score: perfect match (0 distance) = 1.0, 
        # at threshold = 0.5, way above threshold approaches 0
        if avg_l1_distance <= PITCH_TOLERANCE_THRESHOLD:
            # Within threshold: linear scale from 0.5 to 1.0
            l1_score = 0.5 + 0.5 * (1.0 - avg_l1_distance / PITCH_TOLERANCE_THRESHOLD)
        else:
            # Above threshold: exponential decay
            excess = avg_l1_distance - PITCH_TOLERANCE_THRESHOLD
            l1_score = 0.5 * np.exp(-excess / PITCH_TOLERANCE_THRESHOLD)
        
        # Weighted combination: higher score = better match
        combined_score = (EXACT_MATCH_WEIGHT * exact_match_ratio) + (L1_WEIGHT * l1_score)
        
        # Accept match if combined score meets threshold
        if combined_score >= COMBINED_SCORE_THRESHOLD:
            # Match found: record as span (start_index, end_index)
            end_index = i + R_len - 1
            spans.append((i, end_index))

    return ref_id, spans


# --- Constants (Define these in your main script) ---
# PITCH_TOLERANCE_THRESHOLD must be redefined for this method. 
# It now represents the maximum allowable L2 norm difference.
# A small value (e.g., 5-20) is usually a good starting point.
PITCH_TOLERANCE_THRESHOLD_HIST = 15 
GAP_NOTE_THRESHOLD_HIST = 5

def _scan_single_reference_histogram(
    ref_data: Dict, 
    V_P: np.ndarray, 
    P_len: int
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
    ref_id = ref_data['id']
    
    # 1. Prepare Reference Vector (V_R) and Pitch Range
    if isinstance(ref_data.get('feature_vector'), str):
        V_R = np.array([int(p) for p in ref_data['feature_vector'].split(',')])
    else:
        V_R = np.array(ref_data['feature_vector'])
        
    R_len = len(V_R)

    if R_len == 0 or P_len < R_len:
        return ref_id, []

    # 2. Pre-calculate the Reference Histogram and Max Pitch Value
    # This captures the full octave information (e.g., 60=C4, 72=C5)
    all_pitches = np.concatenate([V_R, V_P])
    min_pitch = int(np.min(all_pitches))
    max_pitch = int(np.max(all_pitches))
    
    # The histogram bins will cover the entire range of pitches found in both.
    bins = np.arange(min_pitch, max_pitch + 2) # +2 for one past the max and to make it inclusive

    # Calculate the normalized histogram for the reference
    H_R, _ = np.histogram(V_R, bins=bins, density=True)
    
    # --- Optimized Sliding Window and Scoring ---
    
    scores = []
    
    # Calculate the L2 distance (Euclidean Norm) for every possible starting position
    # The window size is fixed to the reference length for direct comparison.
    for i in range(P_len - R_len + 1):
        window = V_P[i:i + R_len]
        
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
SEARCH_LOOKAHEAD = 8 

# Minimum percentage of the reference notes that must be found to count as a match.
# 1.0 = You must play every single note in the reference.
# 0.8 = You can skip/miss 20% of the notes and still match.
MATCH_COMPLETENESS_THRESHOLD = 0.9

def _scan_single_reference_sequential(
    ref_data: Dict, 
    V_P: np.ndarray, 
    P_len: int
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    Scans for a reference using a Fuzzy Sequential Search.
    Enforces order but allows for insertions (wrong notes) and tempo variation.
    """
    ref_id = ref_data['id']
    
    # 1. Parse Reference Vector
    if isinstance(ref_data.get('feature_vector'), str):
        V_R = np.array([int(p) for p in ref_data['feature_vector'].split(',')])
    else:
        V_R = np.array(ref_data['feature_vector'])
    
    R_len = len(V_R)
    if R_len == 0 or P_len < R_len:
        return ref_id, []

    matches = []
    
    # P_idx is our cursor in the Performance (V_P)
    P_idx = 0
    
    while P_idx < P_len:
        # Optimization: Fast-forward to find the START note of the reference
        # We search in V_P starting from current P_idx
        start_note = V_R[0]
        
        # Look for the first note of the reference in the remaining performance
        # np.where returns indices relative to the slice, so we add P_idx back
        potential_starts = np.where(V_P[P_idx:] == start_note)[0]
        
        if len(potential_starts) == 0:
            break # Reference start note never appears again
            
        # Move our global cursor to the first found instance of the start note
        current_p_idx = P_idx + potential_starts[0]
        
        # --- Attempt to Match the Sequence ---
        match_start_index = current_p_idx
        match_end_index = -1
        
        r_cursor = 1 # We already found V_R[0], so we start looking for V_R[1]
        p_cursor = current_p_idx + 1 # Start searching performance from the next note
        
        notes_matched = 1
        
        while r_cursor < R_len and p_cursor < P_len:
            target_note = V_R[r_cursor]
            
            # Define the search window in the performance (from p_cursor to p_cursor + LOOKAHEAD)
            window_end = min(p_cursor + SEARCH_LOOKAHEAD, P_len)
            search_window = V_P[p_cursor : window_end]
            
            # Check if target_note exists in this small window
            found_indices = np.where(search_window == target_note)[0]
            
            if len(found_indices) > 0:
                # FOUND IT!
                # Jump the performance cursor to just after this found note
                offset = found_indices[0]
                p_cursor = p_cursor + offset + 1 
                r_cursor += 1
                notes_matched += 1
                match_end_index = p_cursor - 1 # Update the end of the match
            else:
                # NOT FOUND within lookahead.
                # This might be a missing note in your playing.
                # We skip the reference note (give up on it) and try to find the NEXT reference note.
                r_cursor += 1
                # We do NOT advance p_cursor substantially, essentially "waiting" 
                # for the sequence to pick back up, but we prevent infinite loops.
                # (Optional: advance p_cursor by 1 to keep moving forward)
                # p_cursor += 0 

        # --- Evaluate the Candidate Span ---
        match_percentage = notes_matched / R_len
        
        if match_percentage >= MATCH_COMPLETENESS_THRESHOLD:
            # Valid Match
            matches.append((int(match_start_index), int(match_end_index)))
            # Move main P_idx past this match to avoid overlapping detection of the same notes
            P_idx = match_end_index + 1
        else:
            # Failed Match
            # We found the start, but the rest didn't follow.
            # Advance P_idx by 1 so we can look for a new start note immediately after
            P_idx = match_start_index + 1

    return ref_id, matches

def scan_performance(
    performance_notes: List[Note], 
    reference_library: List[Dict], 
    max_workers: int = MAX_WORKERS
) -> Dict[int, List[Tuple[int, int]]]:
    """
    Scans a long performance against all references using multi-processing
    for parallel execution.
    """
    
    # 1. Prepare Performance Feature Vector (V_P)
    V_P = np.array([n.pitch for n in performance_notes])
    P_len = len(V_P)
    
    # Use the process pool to run scans in parallel
    all_spans = {}
    
    # Calculate effective max workers (don't exceed the number of references)
    effective_workers = min(max_workers, len(reference_library))

    print(f"Starting parallel scan with {effective_workers} processes...")

    # Use ProcessPoolExecutor for CPU-bound tasks (the NumPy calculations)
    with concurrent.futures.ProcessPoolExecutor(max_workers=effective_workers) as executor:
        
        # Submit each reference scan as a separate job
        # `executor.submit` takes the function and its arguments
        futures = {
            executor.submit(_scan_single_reference_sequential, ref_data, V_P, P_len): ref_data['id']
            for ref_data in reference_library
        }

        # Gather results as they complete
        for future in concurrent.futures.as_completed(futures):
            try:
                ref_id, spans = future.result()
                all_spans[ref_id] = spans
            except Exception as exc:
                print(f"Reference ID {futures[future]} generated an exception: {exc}")
                
    return all_spans
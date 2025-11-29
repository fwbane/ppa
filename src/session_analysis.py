import numpy as np
import concurrent.futures
import os
from typing import List, Dict, Tuple
from .note import Note

# --- Configuration (Can be placed in a config file or passed as argument) ---
# Default to 8 processes, or the number of CPU cores if fewer.
MAX_WORKERS = 8 
PITCH_TOLERANCE_THRESHOLD = 1.0  # Average pitch deviation allowed per note
GAP_NOTE_THRESHOLD = 50          # Minimum notes in a gap to separate two spans
# --------------------------------------------------------------------------

def _scan_single_reference(
    ref_data: Dict, 
    V_P: np.ndarray, 
    P_len: int
) -> Tuple[int, List[Tuple[int, int]]]:
    """
    Worker function to scan a single reference against the performance vector.
    Runs in a separate process.
    """
    ref_id = ref_data['id']
    V_R = np.array(ref_data['feature_vector']) # V_R is already a list of ints
    R_len = len(V_R)

    if R_len == 0 or P_len < R_len:
        return ref_id, [] # Return empty spans if invalid

    MAX_TOTAL_PITCH_DEVIATION = PITCH_TOLERANCE_THRESHOLD * R_len
    
    current_spans = []
    current_start_index = -1
    last_match_index = -1
    
    # --- Optimized Sliding Window and Scoring ---
    
    # Pre-allocate scores list based on possible starting positions
    scores = []
    
    # Calculate the L1 distance for every possible starting position
    for i in range(P_len - R_len + 1):
        window = V_P[i:i + R_len]
        # L1 distance: sum(|V_R - window|)
        l1_distance = np.sum(np.abs(V_R - window))
        scores.append((i, l1_distance))

    # --- Identify and Group Spans ---
    for start_index, score in scores:
        end_index = start_index + R_len - 1
        
        if score <= MAX_TOTAL_PITCH_DEVIATION:
            # Match Found
            
            if current_start_index == -1:
                # Start of a new span
                current_start_index = start_index
            
            # Update the last matched point
            last_match_index = end_index

        elif current_start_index != -1:
            # Mismatch occurred, end the current span if the gap is too large

            # Gap size is the distance between the start of this failed window
            # and the end of the last successful window.
            gap_size = start_index - (last_match_index + 1)
            
            if gap_size >= GAP_NOTE_THRESHOLD:
                # Gap is large enough to finalize the previous span
                current_spans.append((current_start_index, last_match_index))
                
                # Reset
                current_start_index = -1
                last_match_index = -1
    
    # Finalize the Last Span
    if current_start_index != -1:
        current_spans.append((current_start_index, last_match_index))

    return ref_id, current_spans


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
            executor.submit(_scan_single_reference, ref_data, V_P, P_len): ref_data['id']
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
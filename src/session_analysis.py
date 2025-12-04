import numpy as np
import concurrent.futures
from typing import List, Dict, Tuple
from .note import Note
from .common import get_logger
from multiprocessing import Pool, cpu_count
from .dtw import calculate_pitch_dtw_score, preprocess_sort_chords
from .library_manager import get_reference_by_id
from .load_midi import load_midi_notes

logger = get_logger(__name__)
# --- Configuration (Can be placed in a config file or passed as argument) ---
# Default to 8 processes, or the number of CPU cores if fewer.
MAX_WORKERS = min(8, cpu_count())
# PITCH_TOLERANCE_THRESHOLD = (
#     0.85  # Average pitch deviation allowed per note (for L1 distance)
# )
# L1_WEIGHT = 0.3  # Weight for L1 distance in combined score (0.0-1.0)
# EXACT_MATCH_WEIGHT = (
#     0.7  # Weight for exact match ratio in combined score (0.0-1.0)
# )
# COMBINED_SCORE_THRESHOLD = (
#     0.55  # Minimum combined score to accept a match (0.0-1.0)
# )
SILENCE_TIME_THRESHOLD = (
    0.09  # Minimum time gap (seconds) to consider as silence boundary
)
MAX_EXPANSION_RATIO = (
    0.8  # Maximum expansion allowed as ratio of original span length (0.5 = 50%)
)
# DTW_COST_THRESHOLD = (
#     10.0  # Maximum normalized DTW cost per note to consider a match
# )
# QUICK_MATCH_REFERENCE_NOTES = 50  # Number of reference notes to use for quick match
# SLIDING_WINDOW_SIZE = 100  # Size of sliding window in performance notes
# # --------------------------------------------------------------------------

# # --- Constants (Define these in your main script) ---
# # PITCH_TOLERANCE_THRESHOLD must be redefined for this method.
# # It now represents the maximum allowable L2 norm difference.
# # A small value (e.g., 5-20) is usually a good starting point.
# PITCH_TOLERANCE_THRESHOLD_HIST = 15
# GAP_NOTE_THRESHOLD_HIST = 5


# # --- Constants ---
# # How many notes ahead we look for the next correct note before giving up.
# # If you play messy (lots of wrong notes in between), increase this.
# SEARCH_LOOKBEHIND = 5
# SEARCH_LOOKAHEAD = 5 

# # Minimum percentage of the reference notes that must be found to count as a match.
# # 1.0 = You must play every single note in the reference.
# # 0.8 = You can skip/miss 20% of the notes and still match.
# MATCH_COMPLETENESS_THRESHOLD = 0.75

def refine_spans_with_silence(
    spans: List[Tuple[int, int]], performance_notes: List[Note], len_ref: int
) -> List[Tuple[int, int]]:
    """
    Refines detected spans by expanding them backward and forward until silence boundaries.
    
    For each span, expands the boundaries until encountering a time gap that exceeds
    SILENCE_TIME_THRESHOLD, indicating a silence boundary.
    
    Args:
        spans: List of (start_idx, end_idx) tuples representing detected spans
        performance_notes: Full list of performance notes with timing information
        
    Returns:
        List of refined (start_idx, end_idx) tuples with expanded boundaries
    """
    if not spans or not performance_notes:
        return spans
    

    refined_spans = []
    perf_len = len(performance_notes) # TODO: do not use this to bound search space, instead use next start index (need to sort the spans!)
    
    for start_idx, end_idx in spans:
        # Validate indices
        if start_idx < 0 or end_idx >= perf_len or start_idx > end_idx:
            continue

        max_expansion_notes = int(len_ref * MAX_EXPANSION_RATIO/2)
        max_length = int(len_ref + (MAX_EXPANSION_RATIO * len_ref))

        refined_start = start_idx
        refined_end = end_idx
        expansion_backward = 0
        # Expand backward: check time gap between previous note and current span start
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
        
        expansion_forward = 0
        # Expand forward: check time gap between current span end and next note
        # TODO: do not use perf_len to bound search space, instead use next end index (need to sort the spans!)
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

        if refined_end - refined_start + 1 <= max_length:
            refined_spans.append((refined_start, refined_end))
        #TODO: If I have to choose one, which one to choose?
        else:
            refined_spans.append((start_idx,end_idx))

    return refined_spans

def analyze_unclassified_spans(
    all_spans: Dict[int, List[Tuple[int, int]]], 
    performance_notes: List[Note], 
    reference_library: List[Dict]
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


def process_reference(
        r: Dict,
        series: List[int],
        threshold_value: float = 0.15,
        ) -> Tuple[int, float, int, int]:
    """Worker function to process one reference entry."""
    try:
        logger.debug(f"Processing {r['filename']}")
        query = r['feature_vector']

        cost, startidx, endidx = calculate_pitch_dtw_score(query, series, threshold_value=threshold_value)
        
        if cost:
            return (r['id'], cost,  startidx, endidx)
        else:
            logger.debug(f"{r['filename']}, No match found")
            return None

    except Exception as e:
        logger.info(f"{r['filename']}, Search failed ({e})")
        return None

def refine_match(
        reference_notes: List[Note],
        performance_notes: List[Note],
        start_idx: int,
        end_idx: int,
        threshold_value: float = 0.25,
    ) -> Tuple[float, int, int]:
    """Refines matching spans for a single reference using DTW."""
    span = [(start_idx, min(start_idx + len(reference_notes),len(performance_notes)-1))]
    expanded_span = refine_spans_with_silence(span, performance_notes, len(reference_notes))
    expanded_startidx, expanded_endidx = expanded_span[0]
    logger.info(f"expanded span {expanded_span}")
    query = [n.pitch for n in reference_notes]
    series = [n.pitch for n in performance_notes[expanded_startidx:expanded_endidx+1]]
    cost, startidx, endidx = calculate_pitch_dtw_score(query, series, threshold_value=threshold_value)
    logger.info(f"refined DTW cost: {cost}, startidx: {startidx}, endidx: {endidx}")
    return (cost, expanded_startidx + startidx, expanded_startidx + endidx)

def scan_performance(
    performance_notes: List[int], 
    reference_library: List[Dict], 
    max_workers: int = MAX_WORKERS,
) -> List[Tuple[int, float, int, int]]:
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
    # Calculate effective max workers (don't exceed the number of references)
    effective_workers = min(max_workers, len(reference_library))

    logger.info(
        "Starting parallel scan with %d processes against %d references...",
        effective_workers,
        len(reference_library),
    )
    logger.debug("Performance length: %d notes", len(performance_notes))


    with Pool(effective_workers) as pool:
        args = [(ref, performance_notes) for ref in reference_library]
        results = pool.starmap(process_reference, args)

    # Filter out None results
    valid_matches = [res for res in results if res is not None]
    
    return valid_matches
import numpy as np
import concurrent.futures
from typing import List, Dict, Tuple
from .note import Note
from .common import get_logger
from multiprocessing import Pool, cpu_count
from .dtw import calculate_pitch_dtw_score, calculate_note_dtw, get_raw_threshold

logger = get_logger(__name__)
# --- Configuration (Can be placed in a config file or passed as argument) ---
# Default to 8 processes, or the number of CPU cores if fewer.
MAX_WORKERS = min(8, cpu_count())

SILENCE_TIME_THRESHOLD = (
    0.09  # Minimum time gap (seconds) to consider as silence boundary
)
MAX_EXPANSION_RATIO = (
    0.8  # Maximum expansion allowed as ratio of original span length (0.5 = 50%)
)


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
                expansion_backward += 1
        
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
        ) -> List[Tuple[int, float, int, int]]:
    """Worker function to process one reference entry."""
    try:
        logger.debug(f"Processing {r['filename']}")
        query = r['feature_vector']
        
        threshold_value = get_raw_threshold(r['filename'])
        matches = calculate_pitch_dtw_score(query, series, threshold_value=threshold_value)
        return_matches = []
        for match in matches:
            cost, startidx, endidx = match
            if cost is not None:
                return_matches.append((r['id'], cost,  startidx, endidx))
        if return_matches:
            logger.info(f"{r['filename']}, Found {len(return_matches)} matches")
            return return_matches
        else:
            return None
    except Exception as e:
        logger.info(f"{r['filename']}, Search failed ({e})")
        return None

def refine_match(
        reference_notes: List[Note],
        performance_notes: List[Note],
        start_idx: int,
        end_idx: int,
        threshold_value: float = 6,
    ) -> Tuple[float, int, int]:
    """Refines matching spans for a single reference using DTW."""
    span = [(start_idx, min(start_idx + len(reference_notes),len(performance_notes)-1))]
    expanded_span = refine_spans_with_silence(span, performance_notes, len(reference_notes))
    expanded_startidx, expanded_endidx = expanded_span[0]
    logger.info(f"expanded span {expanded_span}")
    query = [n for n in reference_notes]
    series = [n for n in performance_notes[expanded_startidx:expanded_endidx+1]]
    cost, startidx, endidx, path = calculate_note_dtw(query, series, threshold_value=threshold_value)
    num_notes = endidx - startidx + 1
    if (cost/num_notes) > threshold_value:
        logger.info("Refined cost exceeds threshold, trying again with a smaller span")
        series = [n for n in performance_notes[start_idx:expanded_endidx+1]]
        cost2, startidx2, endidx2, path2 = calculate_note_dtw(query, series, threshold_value=threshold_value)
        num_notes2 = endidx2 - startidx2 + 1  # Recalculate num_notes after retry
        if (cost2/num_notes2) > threshold_value:
            logger.info(f"Refined cost {cost} (normalized cost {cost/num_notes}) exceeds threshold {threshold_value}. Discarding match.")
            return (np.inf, -1, -1, [])    
        if cost2/num_notes2 < cost/num_notes:
            cost, startidx, endidx, path, num_notes = cost2, startidx2, endidx2, path2, num_notes2
    refined_startidx = expanded_startidx + startidx
    refined_endidx = expanded_startidx + endidx

    path = [
        (
            p[0],                                       # Reference index: Keep as is
            p[1] + expanded_startidx if p[1] != -1 else -1  # Performance index: Add offset ONLY if matched
        ) 
        for p in path
    ]

    logger.info(f"refined DTW cost: {cost} (normalized cost {cost/num_notes}), startidx: {refined_startidx}, endidx: {refined_endidx}")
    return (cost, refined_startidx, refined_endidx, path)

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
    valid_matches = []
    for res in results:
        if res is not  None:
            for r in res:
                if r is not None:
                    valid_matches.append(r)
    valid_matches.sort(key=lambda x: x[2])  # Sort by start_idx
    final_matches = []
    for match in valid_matches:
        # if there are overlapping matches, keep the one with the lowest cost
        if final_matches and not (match[2] > final_matches[-1][3]):
            # Overlap detected
            if match[1] < final_matches[-1][1]:
                final_matches[-1] = match
        else:
            final_matches.append(match)

    return final_matches
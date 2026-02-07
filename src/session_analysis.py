import numpy as np
from typing import List, Dict, Tuple
from .note import Note
from .common import get_logger
from multiprocessing import Pool, cpu_count
from .dtw import (
    calculate_pitch_dtw_score, 
    calculate_note_dtw, 
    get_raw_threshold,
    AlignmentResult,
    preprocess_sort_chords,
)

logger = get_logger(__name__)
# --- Configuration (Can be placed in a config file or passed as argument) ---
# Default to 8 processes, or the number of CPU cores if fewer.
MAX_WORKERS = min(8, cpu_count())

# Anchor-based boundary detection settings
DEFAULT_ANCHOR_SIZE = 8  # Number of notes to use as anchor for boundary detection
DEFAULT_SEARCH_WINDOW = 20  # How many notes to search around coarse boundaries (reduced for safety)
ANCHOR_COST_THRESHOLD = 15.0  # Maximum acceptable anchor cost (above this, use coarse boundary)
SILENCE_TIME_THRESHOLD = 0.09  # Used as fallback heuristic


def _calculate_anchor_cost(
    anchor_notes: List[Note],
    candidate_notes: List[Note],
) -> float:
    """
    Calculate a simple matching cost between anchor notes and candidate notes.
    Uses pitch matching as primary signal, with timing as secondary.
    
    Args:
        anchor_notes: Reference anchor sequence (first/last N notes of reference)
        candidate_notes: Performance notes to match against
        
    Returns:
        Cost value (lower is better match)
    """
    if not anchor_notes or not candidate_notes:
        return np.inf
    
    # Sort both by pitch for chord-invariant comparison
    anchor_sorted = preprocess_sort_chords(anchor_notes)
    candidate_sorted = preprocess_sort_chords(candidate_notes)
    
    # Extract pitch sequences
    anchor_pitches = [n.pitch for n in anchor_sorted]
    candidate_pitches = [n.pitch for n in candidate_sorted]
    
    # Simple pitch-based cost: count mismatches
    min_len = min(len(anchor_pitches), len(candidate_pitches))
    if min_len == 0:
        return np.inf
    
    pitch_cost = sum(
        abs(anchor_pitches[i] - candidate_pitches[i]) 
        for i in range(min_len)
    )
    
    # Penalize length mismatch
    length_penalty = abs(len(anchor_pitches) - len(candidate_pitches)) * 2.0
    
    return pitch_cost + length_penalty


def find_boundary_anchors(
    reference_notes: List[Note],
    performance_notes: List[Note],
    coarse_start: int,
    coarse_end: int,
    anchor_size: int = DEFAULT_ANCHOR_SIZE,
    search_window: int = DEFAULT_SEARCH_WINDOW,
) -> Tuple[int, int]:
    """
    Find precise boundaries by matching first/last N reference notes
    against a search window around the coarse boundaries.
    
    Uses a conservative approach: only adjusts boundaries if a high-quality
    anchor match is found. Falls back to coarse boundaries otherwise.
    
    Args:
        reference_notes: Full reference note sequence
        performance_notes: Full performance note sequence
        coarse_start: Approximate start index from coarse matching
        coarse_end: Approximate end index from coarse matching
        anchor_size: Number of notes to use as anchor (default 8)
        search_window: How many notes to search around boundaries (default 20)
        
    Returns:
        Tuple of (refined_start, refined_end) indices in performance_notes
    """
    perf_len = len(performance_notes)
    ref_len = len(reference_notes)
    
    # Clamp anchor size to reference length
    anchor_size = min(anchor_size, ref_len // 2, 12)
    if anchor_size < 3:
        # Reference too short for anchor-based detection, use coarse boundaries
        return coarse_start, min(coarse_end, perf_len - 1)
    
    # Extract anchor sequences from reference
    start_anchor = reference_notes[:anchor_size]
    end_anchor = reference_notes[-anchor_size:]
    
    # --- Find best START boundary ---
    # Search in a limited window around coarse_start
    search_start = max(0, coarse_start - search_window)
    search_end_for_start = min(perf_len, coarse_start + search_window)
    
    best_start = coarse_start
    best_start_cost = np.inf
    
    # Slide window to find best match for start anchor
    for candidate_start in range(search_start, min(search_end_for_start, perf_len - anchor_size + 1)):
        candidate_notes = performance_notes[candidate_start:candidate_start + anchor_size]
        cost = _calculate_anchor_cost(start_anchor, candidate_notes)
        
        # Add small preference for staying close to coarse boundary
        distance_penalty = abs(candidate_start - coarse_start) * 0.1
        adjusted_cost = cost + distance_penalty
        
        if adjusted_cost < best_start_cost:
            best_start_cost = adjusted_cost
            best_start = candidate_start
    
    # If anchor match quality is poor, fall back to coarse start
    if best_start_cost > ANCHOR_COST_THRESHOLD:
        logger.debug(f"Start anchor cost {best_start_cost:.2f} exceeds threshold, using coarse start {coarse_start}")
        best_start = coarse_start
    
    # --- Find best END boundary ---
    # Search in a limited window around coarse_end
    search_start_for_end = max(0, coarse_end - search_window)
    search_end = min(perf_len, coarse_end + search_window)
    
    best_end = min(coarse_end, perf_len - 1)
    best_end_cost = np.inf
    
    # Slide window to find best match for end anchor
    for candidate_end in range(search_start_for_end + anchor_size - 1, search_end):
        candidate_start_idx = candidate_end - anchor_size + 1
        if candidate_start_idx < 0:
            continue
        candidate_notes = performance_notes[candidate_start_idx:candidate_end + 1]
        cost = _calculate_anchor_cost(end_anchor, candidate_notes)
        
        # Add small preference for staying close to coarse boundary
        distance_penalty = abs(candidate_end - coarse_end) * 0.1
        adjusted_cost = cost + distance_penalty
        
        if adjusted_cost < best_end_cost:
            best_end_cost = adjusted_cost
            best_end = candidate_end
    
    # If anchor match quality is poor, fall back to coarse end
    if best_end_cost > ANCHOR_COST_THRESHOLD:
        logger.debug(f"End anchor cost {best_end_cost:.2f} exceeds threshold, using coarse end {coarse_end}")
        best_end = min(coarse_end, perf_len - 1)
    
    # Ensure start < end
    if best_start >= best_end:
        logger.warning(
            f"Anchor detection produced invalid range ({best_start}, {best_end}), "
            f"falling back to coarse boundaries ({coarse_start}, {coarse_end})"
        )
        return coarse_start, min(coarse_end, perf_len - 1)
    
    logger.debug(
        f"Anchor boundary detection: coarse ({coarse_start}, {coarse_end}) -> "
        f"refined ({best_start}, {best_end}), costs: start={best_start_cost:.2f}, end={best_end_cost:.2f}"
    )
    
    return best_start, best_end


def refine_spans_with_silence(
    spans: List[Tuple[int, int]], performance_notes: List[Note], len_ref: int
) -> List[Tuple[int, int]]:
    """
    DEPRECATED: Use find_boundary_anchors instead.
    
    Kept for backward compatibility. Refines detected spans by expanding 
    them backward and forward until silence boundaries.
    """
    if not spans or not performance_notes:
        return spans
    
    refined_spans = []
    perf_len = len(performance_notes)
    max_expansion_ratio = 0.8
    
    for start_idx, end_idx in spans:
        if start_idx < 0 or end_idx >= perf_len or start_idx > end_idx:
            continue

        max_expansion_notes = int(len_ref * max_expansion_ratio / 2)
        max_length = int(len_ref + (max_expansion_ratio * len_ref))

        refined_start = start_idx
        refined_end = end_idx
        expansion_backward = 0
        
        while refined_start > 0:
            if expansion_backward >= max_expansion_notes:
                break
            prev_note_end = performance_notes[refined_start - 1].end_time
            current_note_start = performance_notes[refined_start].start_time
            time_gap = current_note_start - prev_note_end
            
            if time_gap > SILENCE_TIME_THRESHOLD:
                break
            else:
                refined_start -= 1
                expansion_backward += 1
        
        expansion_forward = 0
        while refined_end < perf_len - 1:
            if expansion_forward >= max_expansion_notes:
                break
            current_note_end = performance_notes[refined_end].end_time
            next_note_start = performance_notes[refined_end + 1].start_time
            time_gap = next_note_start - current_note_end
            
            if time_gap > SILENCE_TIME_THRESHOLD:
                break
            else:
                refined_end += 1
                expansion_forward += 1

        if refined_end - refined_start + 1 <= max_length:
            refined_spans.append((refined_start, refined_end))
        else:
            refined_spans.append((start_idx, end_idx))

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
        ) -> List[AlignmentResult]:
    """Worker function to process one reference entry."""
    try:
        logger.debug(f"Processing {r['filename']}")
        query = r['feature_vector']
        
        threshold_value = get_raw_threshold(r['filename'])
        return_matches = calculate_pitch_dtw_score(
            query, 
            series, 
            threshold_value=threshold_value,
            ref_id=r['id'],
            ref_title=r.get('title', '')
        )
        
        # Filter for valid matches only
        return_matches = [m for m in return_matches if m.is_valid]
        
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
    ref_id: int,
    threshold_value: float = 6,
) -> AlignmentResult:
    """
    Refines matching spans for a single reference using anchor-based boundary 
    detection followed by full DTW alignment.
    
    Args:
        reference_notes: Full reference note sequence
        performance_notes: Full performance note sequence  
        start_idx: Coarse start index from initial matching
        end_idx: Coarse end index from initial matching
        ref_id: Reference ID
        threshold_value: Maximum normalized cost to accept
        
    Returns:
        AlignmentResult containing cost, refined start/end, and global path.
        Returns AlignmentResult.invalid() if alignment fails threshold.
    """
    perf_len = len(performance_notes)
    ref_len = len(reference_notes)
    
    if ref_len == 0 or perf_len == 0:
        return AlignmentResult.invalid()
    
    # --- Step 1: Find boundaries using anchor-based detection ---
    # Estimate a reasonable coarse_end based on reference length
    estimated_end = min(start_idx + ref_len + ref_len // 4, perf_len - 1)
    coarse_end = max(end_idx, estimated_end)
    
    expanded_start, expanded_end = find_boundary_anchors(
        reference_notes=reference_notes,
        performance_notes=performance_notes,
        coarse_start=start_idx,
        coarse_end=coarse_end,
    )
    
    logger.debug(
        f"Boundary detection: coarse ({start_idx}, {end_idx}) -> "
        f"expanded ({expanded_start}, {expanded_end})"
    )
    
    # --- Step 2: Run DTW on the expanded window ---
    series = performance_notes[expanded_start:expanded_end + 1]
    result = calculate_note_dtw(
        reference_notes, series, threshold_value=threshold_value
    )
    
    # Check if alignment is valid
    if not result.is_valid:
        logger.info("DTW alignment failed to find valid path")
        return AlignmentResult.invalid()
    
    normalized_cost = result.normalized_cost
    
    # --- Step 3: If first attempt fails threshold, try tighter window ---
    if normalized_cost > threshold_value:
        logger.debug(
            f"First attempt normalized cost {normalized_cost:.2f} exceeds threshold {threshold_value}, "
            "trying tighter window"
        )
        
        # Try with original start (in case anchor detection expanded too far back)
        tighter_start = max(expanded_start, start_idx)
        series2 = performance_notes[tighter_start:expanded_end + 1]
        result2 = calculate_note_dtw(
            reference_notes, series2, threshold_value=threshold_value
        )
        
        if result2.is_valid:
            if result2.normalized_cost < normalized_cost:
                # Use the tighter window result
                result = result2
                expanded_start = tighter_start
                normalized_cost = result.normalized_cost
    
    # Final threshold check
    if normalized_cost > threshold_value:
        logger.info(
            f"Refined cost {result.cost:.2f} (normalized {normalized_cost:.2f}) "
            f"exceeds threshold {threshold_value}. Discarding match."
        )
        return AlignmentResult.invalid()
    
    # --- Step 4: Translate local indices to global performance indices ---
    refined_start = expanded_start + result.perf_start
    refined_end = expanded_start + result.perf_end
    
    # Translate path indices from local (slice) to global (full performance)
    global_path = [
        (
            ref_idx,
            perf_idx + expanded_start if perf_idx != -1 else -1
        )
        for ref_idx, perf_idx in result.path
    ]
    
    logger.info(
        f"Refined DTW: cost={result.cost:.2f} (normalized={normalized_cost:.2f}), "
        f"span=({refined_start}, {refined_end}), notes={result.num_notes_matched}"
    )
    
    return AlignmentResult(
        cost=result.cost,
        path=global_path,
        perf_start=refined_start,
        perf_end=refined_end,
        ref_id=ref_id
    )

def scan_performance(
    performance_notes: List[int], 
    reference_library: List[Dict], 
    max_workers: int = MAX_WORKERS,
) -> List[AlignmentResult]:
    """
    Scans a long performance against all references using multi-processing
    for parallel execution.
    
    Args:
        performance_notes: Full list of performance notes
        reference_library: List of reference dictionaries with 'id', 'feature_vector', and 'filename'
        max_workers: Maximum number of parallel workers
    
    Returns:
        List of AlignmentResult objects representing valid matches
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
        if res is not None:
            for r in res:
                if r is not None:
                    valid_matches.append(r)
    
    valid_matches.sort(key=lambda x: x.perf_start)  # Sort by start_idx
    
    final_matches = []
    for match in valid_matches:
        # if there are overlapping matches, keep the one with the lowest cost
        if final_matches and not (match.perf_start > final_matches[-1].perf_end):
            # Overlap detected
            if match.cost < final_matches[-1].cost:
                final_matches[-1] = match
        else:
            final_matches.append(match)

    return final_matches
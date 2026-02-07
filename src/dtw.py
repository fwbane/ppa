from typing import Dict, List, Tuple
from dtaidistance.subsequence.dtw import subsequence_alignment
import numpy as np
from .alignmentResult import AlignmentResult
from .common import get_logger
from .note import Note

logger = get_logger(__name__)

# Chord tolerance for grouping simultaneous notes
DEFAULT_CHORD_TOLERANCE = 0.05  
# DEFAULT_CHORD_TOLERANCE = 0.05   # Consider a more permissive tolerance

THRESHOLDS = {'arp': 0.15,
              'scale': 0.15,
              'default': 0.35}

REFINED_THRESHOLDS = {'arp': 6.0,
                      'scale': 6.0,
                      'default': 11.0}

def get_raw_threshold(fp: str) -> float:
    if '_arp_' in fp:
        return THRESHOLDS['arp']
    elif '_scale_' in fp:
        return THRESHOLDS['scale']
    else:
        return THRESHOLDS['default']
    
def get_refined_threshold(fp: str) -> float:
    if '_arp_' in fp:
        return REFINED_THRESHOLDS['arp']
    elif '_scale_' in fp:
        return REFINED_THRESHOLDS['scale']
    else:
        return REFINED_THRESHOLDS['default']


def preprocess_sort_chords(
    notes: List[Note], 
    tolerance: float = DEFAULT_CHORD_TOLERANCE
) -> List[Note]:
    """
    Sorts simultaneous notes by pitch to allow DTW to match chords regardless of note order.
    Returns a new list of notes where near-simultaneous notes are sorted by pitch for sequence matching.
    
    Args:
        notes: List of Note objects to process
        tolerance: Time window (seconds) to consider notes as part of the same chord. Default 50ms.
    """
    if not notes: 
        return []
    
    # Sort primarily by time to ensure linear processing
    notes_time_sorted = sorted(notes, key=lambda x: x.start_time)
    
    result = []
    i = 0
    while i < len(notes_time_sorted):
        # Find group of notes starting within tolerance of the current note
        window_start = notes_time_sorted[i].start_time
        j = i
        chord_group = []
        
        while j < len(notes_time_sorted) and (notes_time_sorted[j].start_time - window_start) <= tolerance:
            chord_group.append(notes_time_sorted[j])
            j += 1
        
        # Sort this specific group by pitch
        chord_group.sort(key=lambda n: n.pitch)
        result.extend(chord_group)
        i = j
    return result

def preprocess_sort_chords_with_map(
    notes: List[Note], 
    tolerance: float = DEFAULT_CHORD_TOLERANCE
) -> Tuple[List[Note], List[int]]:
    """
    Sorts simultaneous notes by pitch while maintaining a mapping to original indices.
    
    Args:
        notes: List of Note objects to process
        tolerance: Time window (seconds) to consider notes as part of the same chord. Default 50ms.
    
    Returns:
        sorted_notes: The list of Note objects after sorting chords.
        original_indices: A list where original_indices[k] is the original index of the note at sorted position k.
    """
    if not notes: 
        return [], []

    # Pair notes with their original index: [(Note_0, 0), (Note_1, 1), ...]
    # We sort primarily by time to ensure the window logic works linearly
    indexed_notes = sorted(enumerate(notes), key=lambda x: x[1].start_time)
    
    sorted_notes = []
    original_indices = []
    
    i = 0
    while i < len(indexed_notes):
        # Start of a potential chord group
        _, current_note = indexed_notes[i]
        window_start = current_note.start_time
        
        # Find all notes within the tolerance window
        j = i
        chord_group = []
        
        while j < len(indexed_notes):
            idx, note = indexed_notes[j]
            if (note.start_time - window_start) <= tolerance:
                chord_group.append((idx, note))
                j += 1
            else:
                break
        
        # Sort ONLY this specific chord group by pitch
        # x[1] is the Note object
        chord_group.sort(key=lambda x: x[1].pitch)
        
        # Unpack and extend result lists
        for original_idx, note in chord_group:
            sorted_notes.append(note)
            original_indices.append(original_idx)
            
        i = j

    return sorted_notes, original_indices

def calculate_pitch_dtw_score(
    reference_notes: List[int],
    performance_notes: List[int],
    threshold_value: float = np.inf,
    ref_id: int = -1,
    ref_title: str = ""
) -> List[AlignmentResult]:
    """
    Calculates the DTW score between two sequences of MIDI pitch values.
    Used for coarse-grain matching of performance to reference. 
    Returns a list of AlignmentResult objects (without path).
    """
    sa = subsequence_alignment(reference_notes, performance_notes)
    matches = sa.best_matches()
    return_matches = []
    for match in matches:
        if match.value <= threshold_value:
            startidx, endidx = match.segment
            cost = match.value
            return_matches.append(AlignmentResult(
                cost=cost,
                path=[],
                perf_start=startidx,
                perf_end=endidx,
                ref_id=ref_id,
                ref_title=ref_title
            ))
    
    if not return_matches:
        return [AlignmentResult.invalid()]
        
    return return_matches

def calculate_note_dtw(
        reference_notes: List[Note],
        performance_notes: List[Note],
        threshold_value: float = np.inf,
        weights: Dict = None
    ) -> AlignmentResult:
    """
    Calculates the DTW alignment between two sequences of Note objects.
    Used for fine-grain cost calculation and alignment of performance to reference.
    Returns an AlignmentResult object containing cost, start/end indexes, and path.
    """
# --- A. Pre-process with Mapping ---
    # We get the sorted notes for calculation, and the maps to restore original order later
    ref_notes_proc, ref_map = preprocess_sort_chords_with_map(reference_notes)
    perf_notes_proc, perf_map = preprocess_sort_chords_with_map(performance_notes)
    
    N = len(ref_notes_proc)
    M = len(perf_notes_proc)

    if N == 0 or M == 0:
        return AlignmentResult.invalid()

    # --- B. Define Weights ---
    default_weights = {
        "pitch_mismatch": 2.0,
        "timing_mismatch": 0.2,
        "duration_mismatch": 0.5,
        "velocity_mismatch": 0.1,
        "deletion_penalty": 10.0,   # Missed Reference (Vertical)
        "insertion_penalty": 0.5,   # Extra Performance (Horizontal)
    }
    W = weights if weights is not None else default_weights

    ref_time_offset = ref_notes_proc[0].start_time 
    perf_time_offset = perf_notes_proc[0].start_time

    # --- C. Initialization ---
    C = np.full((N + 1, M + 1), np.inf)
    C[0, 0] = 0.0

    for i in range(1, N + 1):
        C[i, 0] = i * W["deletion_penalty"]
    for j in range(1, M + 1):
        C[0, j] = 0.0  # Open-begin: no penalty for starting at any point in the performance slice

    # --- D. Forward Pass (Calculation) ---
    for i in range(1, N + 1):
        ref = ref_notes_proc[i - 1]
        t_ref = ref.start_time - ref_time_offset

        for j in range(1, M + 1):
            perf = perf_notes_proc[j - 1]
            t_perf = perf.start_time - perf_time_offset

            dist = (
                abs(ref.pitch - perf.pitch) * W["pitch_mismatch"]
                + abs(t_ref - t_perf) * W["timing_mismatch"]
                + abs(ref.duration - perf.duration) * W["duration_mismatch"]
                + abs(ref.velocity - perf.velocity) * W["velocity_mismatch"]
            )

            cost_match = C[i - 1, j - 1]
            cost_delete = C[i - 1, j] + W["deletion_penalty"]
            cost_insert = C[i, j - 1] + W["insertion_penalty"]

            C[i, j] = dist + min(cost_match, cost_delete, cost_insert)

    # --- E. Find Optimal Subsequence End ---
    last_row = C[N, 1:M + 1]
    if np.all(last_row == np.inf):
        return AlignmentResult.invalid()

    j_min_relative = np.argmin(last_row)
    j_min = j_min_relative + 1 
    final_score = last_row[j_min_relative]
    # TODO: should final_score be adjusted to deduct the cost of the insertions before the first reference note is matched?

    # --- F. Traceback with Index Translation ---
    path = []
    i, j = N, j_min
    
    # Track min/max performance indices to determine the span
    perf_indices_in_path = []

    # For subsequence DTW, trace back until all reference notes are accounted for (i > 0)
    # We don't trace back through open-begin insertions (when i=0 but j>0)
    while i > 0:
        # Standard greedy step selection (using matrix indices i, j)
        costs = []
        if i > 0 and j > 0: costs.append((C[i-1, j-1], (i-1, j-1)))  # Match/substitution
        if i > 0:           costs.append((C[i-1, j], (i-1, j)))      # Deletion (miss ref note)
        if j > 0:           costs.append((C[i, j-1], (i, j-1)))      # Insertion (extra perf note)

        if not costs: break
        _, (next_i, next_j) = min(costs, key=lambda x: x[0])
        
        # Determine move type and encode in path
        # Translate sorted indices back to original indices
        orig_ref_idx = ref_map[i - 1] if i > 0 else -1
        
        if next_i == i - 1 and next_j == j:
            # Deletion: ref note was missed (no matching perf note)
            orig_perf_idx = -1
        elif next_i == i and next_j == j - 1:
            # Insertion: extra perf note (no matching ref note)
            orig_ref_idx = -1
            orig_perf_idx = perf_map[j - 1] if j > 0 else -1
        else:
            # Match/substitution (diagonal move)
            orig_perf_idx = perf_map[j - 1] if j > 0 else -1
        
        path.append((orig_ref_idx, orig_perf_idx))
        
        if orig_perf_idx != -1:
            perf_indices_in_path.append(orig_perf_idx)
        
        i, j = next_i, next_j
        
    path.reverse()

    # --- G. Determine Start/End of Segment ---
    if not perf_indices_in_path:
        return AlignmentResult(cost=final_score, path=path, perf_start=-1, perf_end=-1)

    # The span is defined by the min and max ORIGINAL indices encountered in the path
    j_start = min(perf_indices_in_path)
    j_end = max(perf_indices_in_path)
    
    return AlignmentResult(
        cost=final_score,
        path=path,
        perf_start=j_start,
        perf_end=j_end
    )
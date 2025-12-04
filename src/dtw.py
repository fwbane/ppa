from typing import Dict, List, Tuple
from dtaidistance.subsequence.dtw import subsequence_alignment
import numpy as np

from .common import get_logger
from .note import Note

logger = get_logger(__name__)

def preprocess_sort_chords(notes: List[Note], tolerance: float = 0.05) -> List[Note]:
    """Sorts simultaneous notes by pitch to allow DTW to match chords regardless of note order.
    Returns a new list of notes where near-simultaneous notes are sorted by pitch for sequence matching"""
    if not notes: return []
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

def calculate_pitch_dtw_score(
    reference_notes: List[int],
    performance_notes: List[int],
    threshold_value: float = np.inf
) -> Tuple[float, int, int]:
    """
    Calculates the DTW score between two sequences of MIDI note events. 
    Returns the total cost and the start and end indexes.
    """
    sa = subsequence_alignment(reference_notes, performance_notes)
    match = sa.best_match()
    
    if match and match.value <= threshold_value:
        startidx, endidx = match.segment
        cost = match.distance
    else:
        cost = None
        startidx = -1 
        endidx = -1
    return cost, startidx, endidx
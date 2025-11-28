from .note import Note
from .load_midi import load_midi_notes
from typing import List
from .dtw import calculate_midi_dtw_score
import numpy as np

class Performance:
    """Represents the complete analysis of a performance against a reference score."""
    def __init__(self, reference_path, performance_path):
        self.reference_notes: List[Note] = load_midi_notes(reference_path)
        self.performance_notes: List[Note] = load_midi_notes(performance_path)
        self.alignment_score: float = 0.0
        self.alignment_path: np.ndarray = None # The array of indices
    
    def run_dtw_analysis(self, weights=None):
        # The DTW function now takes lists of Note objects
        self.alignment_score, self.alignment_path = calculate_midi_dtw_score(
            self.reference_notes, 
            self.performance_notes, 
            weights
        )
        # Call a method to apply the analysis results to the Note objects
        self._apply_alignment_results()

    def _apply_alignment_results(self):
        # This is where the magic happens for visualization!
        for ref_idx, perf_idx in self.alignment_path:
            
            # Handling Matched/Substituted Notes (Path Diagonal/Horizontal/Vertical)
            if ref_idx != -1 and perf_idx != -1:
                ref_note = self.reference_notes[ref_idx]
                perf_note = self.performance_notes[perf_idx]
                
                # Calculate the cost again (or pass it through DTW)
                # For simplicity, let's just mark the notes
                perf_note.ref_note_index = ref_idx
                perf_note.match_type = 'match'
                # ... (You'd calculate and store the error_cost here) ...

        # You would also iterate through notes that were NOT in the path to mark 'missed' and 'additional'
        # notes based on the indices in the path.
        pass
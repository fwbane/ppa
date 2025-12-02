from typing import Dict, List, Tuple

import numpy as np

from .common import get_logger
from .dtw import calculate_midi_dtw_score
from .load_midi import load_midi_notes
from .note import Note

logger = get_logger(__name__)


class Performance:
    """Represents the complete analysis of a performance against a reference score."""

    # Thresholds: Fraction of expected duration (e.g., 0.15 = 15% error)
    TIMING_THRESHOLDS = {
        "very_early": 0.20,
        "early_3": 0.15,
        "early_1": 0.05,
        "neutral": 0.05,
        "late_1": 0.05,
        "late_3": 0.15,
        "very_late": 0.20,
    }
    
    LOCAL_PRED_WINDOW = 5

    def __init__(self, reference_path: str = None, performance_path: str = None, 
                 reference_notes: List[Note] = None, performance_notes: List[Note] = None) -> None:
        """
        Initialize Performance with either file paths or Note lists.
        
        Args:
            reference_path: Path to reference MIDI file (if not using reference_notes)
            performance_path: Path to performance MIDI file (if not using performance_notes)
            reference_notes: List of Note objects for reference (if not using reference_path)
            performance_notes: List of Note objects for performance (if not using performance_path)
        """
        if reference_notes is not None:
            self.reference_notes: List[Note] = reference_notes
        elif reference_path is not None:
            self.reference_notes: List[Note] = load_midi_notes(reference_path)
        else:
            raise ValueError("Must provide either reference_path or reference_notes")
            
        if performance_notes is not None:
            self.performance_notes: List[Note] = performance_notes
        elif performance_path is not None:
            self.performance_notes: List[Note] = load_midi_notes(performance_path)
        else:
            raise ValueError("Must provide either performance_path or performance_notes")
            
        self.alignment_score: float = 0.0
        self.alignment_path: np.ndarray = None
        self.weights: Dict[str, float] = {}

    def run_dtw_analysis(self, weights: Dict = None, sakoe_chiba_band: float = None) -> None: 
        """
        Run DTW analysis on the performance against the reference.
        
        Args:
            weights: Optional dictionary of feature weights for DTW
            sakoe_chiba_band: Optional Sakoe-Chiba band width as fraction of sequence length.
                            If None, defaults to 15% of max sequence length.
                            Constrains warping path to stay within diagonal band.
        """
        self.weights = (
            weights
            if weights is not None
            else {
                "pitch_mismatch": 5.0,
                "timing_mismatch": 1.0,
                "duration_mismatch": 0.5,
                "velocity_mismatch": 0.1,
                "gap_penalty": 20.0,
            }
        )

        # Calculate default Sakoe-Chiba band if not provided (10-20% of sequence length)
        if sakoe_chiba_band is None:
            # Default to 15% of sequence length
            sakoe_chiba_band = 0.15

        # Run DTW
        self.alignment_score, self.alignment_path = calculate_midi_dtw_score(
            self.reference_notes, self.performance_notes, self.weights,
            sakoe_chiba_band=sakoe_chiba_band
        )

        # Post-process for visualization
        self.process_dtw_results()
        
    def _get_local_tempo_ratio(self, matched_notes: List[Tuple[Note, Note]], current_index: int) -> float:
        """
        Calculates the average duration ratio (Perf/Ref) of the last K matched notes.
        """
        # Determine the start index for the look-back window
        start_index = max(0, current_index - self.LOCAL_PRED_WINDOW)
        
        # Slice the window of past matched notes
        history = matched_notes[start_index:current_index]
        
        if not history:
            # For the first note(s), assume a ratio of 1.0 (no tempo change)
            return 1.0

        ratios = []
        for ref_note, perf_note in history:
            ref_dur = ref_note.duration
            perf_dur = perf_note.duration
            
            # Avoid division by zero for infinitesimally short notes
            if ref_dur > 1e-6:
                ratios.append(perf_dur / ref_dur)
            else:
                # If reference duration is zero, assume ratio of 1.0
                ratios.append(1.0)
                
        # Return the average scaling factor (alpha)
        return np.mean(ratios)

    def process_dtw_results(self):
        """Calculates tempo-relative errors using a local, predictive model."""
        if self.alignment_path is None: return

        # --- 1. Filter and Prepare Matched Data ---
        valid_mask = (self.alignment_path[:, 0] >= 0) & (self.alignment_path[:, 1] >= 0)
        matched_indices = self.alignment_path[valid_mask]

        if len(matched_indices) < 2:
            print("Warning: Not enough matches for local tempo analysis.")
            return

        # Create a list of (Ref_Note, Perf_Note) pairs for easy lookup
        matched_notes_data = []
        for r_idx, p_idx in matched_indices:
            ref_note = self.reference_notes[r_idx]
            perf_note = self.performance_notes[p_idx]
            matched_notes_data.append((ref_note, perf_note))

        perf_in_path = set(matched_indices[:, 1])
        ref_to_perf = {r: p for r, p in matched_indices}

        # --- 2. Local Prediction and Evaluation ---

        # The state variable to track the *predicted* starting time for the next note
        T_perf_predicted_next = None 
        
        # Last successfully matched performance note start time, used as anchor
        T_perf_last_matched_start = 0.0
        
        # Reference duration of the last note (Ref_n-1), used in the prediction formula
        D_ref_last_matched = 0.0

        for i, ref_note in enumerate(self.reference_notes):
            if i in ref_to_perf:
                # --- Matched Note ---
                j = ref_to_perf[i] 
                perf_note = self.performance_notes[j]
                
                # Tagging
                ref_note.match_type = 'matched'
                perf_note.match_type = 'matched'
                perf_note.ref_note_index = i

                # --- Calculation ---
                if T_perf_predicted_next is None:
                    # Case 1: First Note
                    # Assume T_expected is the actual start time (error = 0) or 
                    # use the raw start time difference if you want to penalize global offset.
                    # For rubato analysis, setting the first error to 0 is common.
                    T_expected_start = perf_note.start_time
                    D_expected = perf_note.duration # Use raw duration for the first one
                else:
                    # Case 2: Notes n > 1
                    T_expected_start = T_perf_predicted_next
                    
                    # Expected duration is simply the Ref duration scaled by the average alpha
                    alpha_avg = self._get_local_tempo_ratio(matched_notes_data, i)
                    D_expected = ref_note.duration * alpha_avg 

                # Errors
                # This is the deviation from the local prediction
                ref_note.signed_timing_error = perf_note.start_time - T_expected_start
                D_expected = max(D_expected, 0.05) # Min 50ms to prevent div/0
                
                # Assign Bucket and Cost (Cost calculation needs to be fully present here!)
                self._assign_error_category(ref_note, D_expected)
                
                # Final Cost Calculation (Ensuring cost isn't 0.00 bug returns)
                timing_cost = abs(ref_note.signed_timing_error) / D_expected * self.weights['timing_mismatch']
                pitch_cost = ref_note.pitch_mismatch_error * self.weights['pitch_mismatch']
                duration_error = abs(perf_note.duration - D_expected)
                duration_cost = duration_error / D_expected * self.weights['duration_mismatch'] 
                ref_note.error_cost = timing_cost + pitch_cost + duration_cost 

                # --- Update Prediction for the NEXT matched note (n+1) ---
                T_perf_last_matched_start = perf_note.start_time
                D_ref_last_matched = ref_note.duration
                
                # Calculate new alpha based on the history *including* the current note
                alpha_next = self._get_local_tempo_ratio(matched_notes_data, i + 1)
                
                # T_expected, n+1 = T_Perf Start, n + D_Ref, n * alpha, n
                T_perf_predicted_next = T_perf_last_matched_start + D_ref_last_matched * alpha_next


            else: # Missed or Additional notes handling (simplified)
                # Note: Handling missed/additional notes in this iterative model requires 
                # a decision on how they affect the prediction state. 
                
                if i in ref_to_perf:
                    # Missed Note (handled by DTW path, but no prediction update)
                    ref_note.match_type = 'missed'
                    ref_note.error_category = 'missed'
                elif i not in ref_to_perf and i < len(self.reference_notes):
                    # Additional Note - Requires inverse map logic (not available here)
                    pass 
        
            if 42 < i < 48 or i == 2:
                logger.info(
                    "\ni = %s\n%s\n%s, %s\n%s",
                    i,
                    ref_note,
                    T_expected_start,
                    T_expected_start + D_expected,
                    perf_note
                )
            else:
                logger.info(
                    "\ni = %s\n%s, %s",
                    i,
                    T_expected_start,
                    T_expected_start + D_expected
                )

        # Re-tag Additional Notes (Requires an inverse map, which is complex without interpolation)
        # Note: If we remove global interpolation, mapping "additional" notes back to the score 
        # is difficult without a secondary, dedicated global tempo calculation.
        # Let's simplify and rely on the frontend to place them using raw time for now.
        for j, perf_note in enumerate(self.performance_notes):
            if j not in perf_in_path:
                perf_note.match_type = 'additional'
                perf_note.error_category = 'additional'
                perf_note.error_cost = self.weights["gap_penalty"]

    def _assign_error_category(self, note: Note, expected_duration: float) -> None:
        """Categorizes the timing error into buckets."""

        # Calculate relative error (percentage of note duration)
        rel_error = note.signed_timing_error / expected_duration
        abs_err = abs(rel_error)

        cat = "neutral"

        if rel_error < 0:  # Early
            if abs_err >= self.TIMING_THRESHOLDS["very_early"]:
                cat = "very_early"
            elif abs_err >= self.TIMING_THRESHOLDS["early_3"]:
                cat = "early_3"
            elif abs_err >= self.TIMING_THRESHOLDS["early_1"]:
                cat = "early_1"
        else:  # Late
            if abs_err >= self.TIMING_THRESHOLDS["very_late"]:
                cat = "very_late"
            elif abs_err >= self.TIMING_THRESHOLDS["late_3"]:
                cat = "late_3"
            elif abs_err >= self.TIMING_THRESHOLDS["late_1"]:
                cat = "late_1"

        note.error_category = cat

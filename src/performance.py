from typing import Dict, List

import numpy as np
from scipy.interpolate import interp1d
from scipy.signal import savgol_filter

from common import get_logger
from dtw import calculate_midi_dtw_score
from load_midi import load_midi_notes
from note import Note
from typing import Dict, List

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

    def __init__(self, reference_path: str, performance_path: str) -> None:
        self.reference_notes: List[Note] = load_midi_notes(reference_path)
        self.performance_notes: List[Note] = load_midi_notes(performance_path)
        self.alignment_score: float = 0.0
        self.alignment_path: np.ndarray = None
        self.weights: Dict[str, float] = {}

    def run_dtw_analysis(self, weights: Dict = None) -> None: 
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

        # Run DTW
        self.alignment_score, self.alignment_path = calculate_midi_dtw_score(
            self.reference_notes, self.performance_notes, self.weights
        )

        # Post-process for visualization
        self.process_dtw_results()

    def process_dtw_results(self) -> None:
        """Calculates tempo-relative errors and assigns visualization tags."""
        if self.alignment_path is None:
            return

        # --- 1. Filter Valid Matches for Interpolation ---
        # Get pairs where both indices are valid (not -1)
        valid_mask = (self.alignment_path[:, 0] >= 0) & (
            self.alignment_path[:, 1] >= 0
        )
        matched_pairs = self.alignment_path[valid_mask]

        if len(matched_pairs) < 5:
            print("Warning: Not enough matches to perform tempo analysis.")
            return

        ref_indices = matched_pairs[:, 0]
        perf_indices = matched_pairs[:, 1]

        # Extract timestamps
        ref_times = np.array(
            [self.reference_notes[i].start_time for i in ref_indices]
        )
        perf_times_raw = np.array(
            [self.performance_notes[j].start_time for j in perf_indices]
        )

        # --- 2. Build Tempo Models ---

        # A. SMOOTHING: Separate 'Intended Tempo' from 'Timing Errors'
        # Window must be odd. Use ~11 notes or less if sequence is short.
        window_len = min(11, len(perf_times_raw))
        if window_len % 2 == 0:
            window_len -= 1

        if window_len > 3:
            perf_times_smooth = savgol_filter(perf_times_raw, window_len, 2)
        else:
            perf_times_smooth = perf_times_raw  # Fallback for tiny sequences

        # B. Forward Model: Ref Time -> Expected Performance Time (Smoothed)
        # Used to judge: "When SHOULD I have played this?"
        tempo_warp_func = interp1d(
            ref_times,
            perf_times_smooth,
            kind="linear",
            fill_value="extrapolate",
        )

        # C. Inverse Model: Performance Time -> Ref Time
        # Used to judge: "Where does this extra note belong on the sheet music?"
        # Use RAW times here because we map the actual event to the score.
        inverse_map_func = interp1d(
            perf_times_raw, ref_times, kind="linear", fill_value="extrapolate"
        )

        # --- 3. Evaluate Notes ---

        ref_to_perf = {r: p for r, p in matched_pairs}
        perf_in_path = set(perf_indices)

        # Iterate Reference Notes
        for i, ref_note in enumerate(self.reference_notes):
            if i in ref_to_perf:
                # --- Matched ---
                j = ref_to_perf[i]
                perf_note = self.performance_notes[j]

                # Tagging
                ref_note.match_type = "matched"
                perf_note.match_type = "matched"
                perf_note.ref_note_index = i

                # Calculate EXPECTED times based on smoothed tempo
                t_expected_start = float(tempo_warp_func(ref_note.start_time))
                t_expected_end = float(tempo_warp_func(ref_note.end_time))
                d_expected = max(
                    t_expected_end - t_expected_start, 0.05
                )  # Min 50ms to prevent div/0

                # Errors
                ref_note.signed_timing_error = (
                    perf_note.start_time - t_expected_start
                )
                ref_note.pitch_mismatch_error = abs(
                    ref_note.pitch - perf_note.pitch
                )
                timing_cost = (
                    abs(ref_note.signed_timing_error)
                    / d_expected
                    * self.weights["timing_mismatch"]
                )
                pitch_cost = (
                    ref_note.pitch_mismatch_error
                    * self.weights["pitch_mismatch"]
                )
                # Calculate duration cost based on relative error
                duration_error = abs(perf_note.duration - d_expected)
                duration_cost = (
                    duration_error
                    / d_expected
                    * self.weights["duration_mismatch"]
                )

                # Assign Bucket
                self._assign_error_category(ref_note, d_expected)

                # Copy analysis to performance note (optional, depending on frontend needs)
                perf_note.signed_timing_error = ref_note.signed_timing_error
                perf_note.error_category = ref_note.error_category
                ref_note.error_cost = timing_cost + pitch_cost + duration_cost

            else:
                # --- Missed ---
                ref_note.match_type = "missed"
                ref_note.error_category = "missed"
                ref_note.error_cost = self.weights["gap_penalty"]
            if 40 < i < 45:
                logger.info(
                    f"""\ni = {i}\n{ref_note}\n{t_expected_start}, {t_expected_end}\n{perf_note}"""
                )
            else:
                logger.info(f"\ni = {i}\n{t_expected_start}, {t_expected_end}")

        # Iterate Performance Notes (Check for Extras)
        for j, perf_note in enumerate(self.performance_notes):
            if j not in perf_in_path:
                # --- Additional ---
                perf_note.match_type = "additional"
                perf_note.error_category = "additional"
                perf_note.error_cost = self.weights["gap_penalty"]

                # Map to Reference Timeline for Visualization
                perf_note.mapped_start_time = float(
                    inverse_map_func(perf_note.start_time)
                )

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

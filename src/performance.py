from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np

from .common import get_logger
from .dtw import calculate_pitch_dtw_score
from .load_midi import load_midi_notes
from .note import Note

try:
    import matplotlib.pyplot as plt

    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False

logger = get_logger(__name__)


class Performance:
    """Represents the complete analysis of a performance against a reference score."""

    # Thresholds: Fraction of expected duration (e.g., 0.15 = 15% error)
    TIMING_THRESHOLDS = {
        "very_early": 0.25,
        "early_3": 0.15,
        "early_1": 0.05,
        "neutral": 0.05,
        "late_1": 0.05,
        "late_3": 0.15,
        "very_late": 0.25,
    }

    LOCAL_PRED_WINDOW = 9

    def __init__(
        self,
        ref_id: int = None,
        performance_path: str = None,
        performance_notes: List[Note] = None,
        
    ) -> None:
        """
        Initialize Performance with either file paths or Note lists.

        Args:
            reference_path: Path to reference MIDI file (if not using reference_notes)
            performance_path: Path to performance MIDI file (if not using performance_notes)
            reference_notes: List of Note objects for reference (if not using reference_path)
            performance_notes: List of Note objects for performance (if not using performance_path)
        """
        if ref_id is not None:
            self.ref_id: int = ref_id
        else:
            raise ValueError(
                "Must provide ref_id"
            )

        if performance_notes is not None:
            self.performance_notes: List[Note] = performance_notes
        elif performance_path is not None:
            self.performance_notes: List[Note] = load_midi_notes(
                performance_path
            )
        else:
            raise ValueError(
                "Must provide either performance_path or performance_notes"
            )

        self.alignment_score: float = 0.0
        self.alignment_path: List[Tuple[int, int]] = None
        self.weights: Dict[str, float] = {}

    # def run_dtw_analysis(
    #     self, weights: Dict = None, sakoe_chiba_band: float = None
    # ) -> None:
    #     """
    #     Run DTW analysis on the performance against the reference.

    #     Args:
    #         weights: Optional dictionary of feature weights for DTW
    #         sakoe_chiba_band: Optional Sakoe-Chiba band width as fraction of sequence length.
    #                         If None, no band constraint is applied (full DTW).
    #                         If provided, constrains warping path to stay within diagonal band.
    #     """
    #     self.weights = (
    #         weights
    #         if weights is not None
    #         else {
    #             "pitch_mismatch": 5.0,
    #             "timing_mismatch": 1.0,
    #             "duration_mismatch": 0.5,
    #             "velocity_mismatch": 0.1,
    #             "gap_penalty": 20.0,
    #         }
    #     )

    #     # Run DTW
    #     # Note: sakoe_chiba_band=None means no band constraint (backward compatible)
    #     # Only apply band if explicitly requested to avoid regression
    #     self.alignment_score, self.alignment_path = calculate_midi_dtw_score(
    #         self.reference_notes,
    #         self.performance_notes,
    #         self.weights,
    #         sakoe_chiba_band=sakoe_chiba_band,  # None by default = no constraint
    #     )

    #     # Post-process for visualization
    #     self.process_dtw_results()

    def _get_local_tempo_ratio(
        self,
        matched_notes: List[Union[Tuple[Note, Note], None]],
        current_index: int,
    ) -> float:
        """
        Calculates the average duration ratio (Perf/Ref) of the last K matched notes.
        Discards max and min ratios in window if they are more than 2 standard deviations from the mean.
        """
        # Determine the start index for the look-back window
        start_index = max(0, current_index - self.LOCAL_PRED_WINDOW)

        # Slice the window of past matched notes and filter out None entries
        history = [
            pair
            for pair in matched_notes[start_index:current_index]
            if pair is not None
        ]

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

        # Need at least 3 ratios to meaningfully filter outliers
        if len(ratios) < 3:
            return np.mean(ratios)

        # Calculate mean and standard deviation
        mean_ratio = np.mean(ratios)
        std_ratio = np.std(ratios)

        # If standard deviation is very small, no need to filter
        if std_ratio < 1e-6:
            return mean_ratio

        # Filter outliers: remove max and min if they are more than 2 std devs from mean
        filtered_ratios = ratios.copy()
        max_ratio = max(filtered_ratios)
        min_ratio = min(filtered_ratios)

        # Remove max if it's an outlier
        if max_ratio > mean_ratio + 2 * std_ratio:
            filtered_ratios.remove(max_ratio)

        # Remove min if it's an outlier (only if we still have ratios left)
        if filtered_ratios and min_ratio < mean_ratio - 2 * std_ratio:
            # Only remove min if it's different from max (in case we already removed it)
            if min_ratio in filtered_ratios:
                filtered_ratios.remove(min_ratio)

        # If we filtered out all ratios, return the original mean
        if not filtered_ratios:
            return mean_ratio

        # Return the mean of filtered ratios
        return np.mean(filtered_ratios)

    def process_dtw_results(self) -> None:
        """Calculates tempo-relative errors using a local, predictive model."""
        if self.alignment_path is None:
            logger.warning(
                "No alignment path found, skipping local tempo analysis."
            )
            return

        # --- 1. Filter and Prepare Matched Data ---
        valid_mask = (self.alignment_path[:, 0] >= 0) & (
            self.alignment_path[:, 1] >= 0
        )
        matched_indices = self.alignment_path[valid_mask]

        if len(matched_indices) < 2:
            print("Warning: Not enough matches for local tempo analysis.")
            return None

        # Handle one-to-many mappings: group matches by reference index
        # and keep only the best (lowest cost) match per reference note
        ref_to_perf_matches = defaultdict(list)
        for r_idx, p_idx in matched_indices:
            ref_to_perf_matches[r_idx].append(p_idx)

        # For each reference note, find the best matching performance note
        # by calculating alignment cost (similar to DTW distance)
        ref_to_perf = {}
        additional_perf_indices = set()

        for r_idx, perf_indices in ref_to_perf_matches.items():
            if len(perf_indices) == 1:
                # Only one match, use it
                ref_to_perf[r_idx] = perf_indices[0]
            else:
                # Multiple matches - find the one with lowest cost
                ref_note = self.reference_notes[r_idx]
                best_p_idx = None
                best_cost = float("inf")

                for p_idx in perf_indices:
                    perf_note = self.performance_notes[p_idx]
                    # Calculate alignment cost (similar to DTW distance calculation)
                    cost = (
                        abs(ref_note.pitch - perf_note.pitch)
                        * self.weights.get("pitch_mismatch", 5.0)
                        + abs(ref_note.start_time - perf_note.start_time)
                        * self.weights.get("timing_mismatch", 1.0)
                        + abs(ref_note.duration - perf_note.duration)
                        * self.weights.get("duration_mismatch", 0.5)
                        + abs(ref_note.velocity - perf_note.velocity)
                        * self.weights.get("velocity_mismatch", 0.1)
                    )

                    if cost < best_cost:
                        best_cost = cost
                        best_p_idx = p_idx

                # Keep the best match
                ref_to_perf[r_idx] = best_p_idx
                # Mark all other matches as additional
                for p_idx in perf_indices:
                    if p_idx != best_p_idx:
                        additional_perf_indices.add(p_idx)

        # perf_in_path now only includes the primary matches (best match per reference)
        perf_in_path = set(ref_to_perf.values())

        # Create a list of (Ref_Note, Perf_Note) pairs indexed by reference note index
        # This is used for tempo ratio calculations and should only include primary matches
        matched_notes_data = []
        for i, ref_note in enumerate(self.reference_notes):
            if i in ref_to_perf:
                perf_note = self.performance_notes[ref_to_perf[i]]
                matched_notes_data.append((ref_note, perf_note))
            else:
                # For unmatched reference notes, append None or skip
                # The _get_local_tempo_ratio function should handle this
                matched_notes_data.append(None)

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
                ref_note.match_type = "matched"
                perf_note.match_type = "matched"
                perf_note.ref_note_index = i
                perf_note.pitch_mismatch_error = abs(
                    ref_note.pitch - perf_note.pitch
                )

                # --- Calculation ---
                if T_perf_predicted_next is None:
                    # Case 1: First Note
                    # Assume T_expected is the actual start time (error = 0) or
                    # use the raw start time difference if you want to penalize global offset.
                    # For rubato analysis, setting the first error to 0 is common.
                    T_expected_start = perf_note.start_time
                    D_expected = (
                        ref_note.duration
                    )  # Use raw duration for the first one
                    O_expected = ref_note.previous_time_offset
                else:
                    # Case 2: Notes n > 1
                    T_expected_start = T_perf_predicted_next

                    # Expected duration is simply the Ref duration scaled by the average alpha
                    alpha_avg = self._get_local_tempo_ratio(
                        matched_notes_data, i
                    )
                    D_expected = ref_note.duration  * alpha_avg
                    O_expected = ref_note.previous_time_offset * alpha_avg

                # Errors
                # This is the deviation from the local prediction
                perf_note.signed_timing_error = (
                    perf_note.start_time - T_expected_start
                )
                D_expected = max(D_expected, 0.05)  # Min 50ms to prevent div/0

                # Assign Bucket and Cost (Cost calculation needs to be fully present here!)
                self._assign_error_category(perf_note, D_expected)

                # Final Cost Calculation (Ensuring cost isn't 0.00 bug returns)
                timing_cost = (
                    abs(perf_note.signed_timing_error)
                    / D_expected
                    * self.weights["timing_mismatch"]
                )
                pitch_cost = (
                    perf_note.pitch_mismatch_error
                    * self.weights["pitch_mismatch"]
                )
                duration_error = abs(perf_note.duration - D_expected)
                duration_cost = (
                    duration_error
                    / D_expected
                    * self.weights["duration_mismatch"]
                )
                perf_note.error_cost = timing_cost + pitch_cost + duration_cost

                # --- Update Prediction for the NEXT matched note (n+1) ---
                T_perf_last_matched_start = perf_note.start_time
                D_ref_last_matched = ref_note.duration
                O_ref_last_matched = ref_note.next_time_offset

                # Calculate new alpha based on the history *including* the current note
                alpha_next = self._get_local_tempo_ratio(
                    matched_notes_data, i + 1
                ) # TODO: Should we just re-use alpha_avg to avoid extra computation?

                # T_expected, n+1 = T_Perf Start, n + O_Ref, n * alpha, n
                T_perf_predicted_next = (
                    T_perf_last_matched_start + O_ref_last_matched * alpha_next
                )

            else:  # Missed or Additional notes handling (simplified)
                # Note: Handling missed/additional notes in this iterative model requires
                # a decision on how they affect the prediction state.
                ref_note.match_type = "missed"
                ref_note.error_category = "missed"
                ref_note.error_cost = self.weights["deletion_penalty"]

            # if 42 < i < 48 or i == 2:
            #     logger.info(
            #         "\ni = %s\n%s\n%s, %s\n%s",
            #         i,
            #         ref_note,
            #         T_expected_start,
            #         T_expected_start + D_expected,
            #         perf_note
            #     )
            # else:
            #     logger.info(
            #         "\ni = %s\n%s, %s",
            #         i,
            #         T_expected_start,
            #         T_expected_start + D_expected
            #     )

        # Re-tag Additional Notes (Requires an inverse map, which is complex without interpolation)
        # Note: If we remove global interpolation, mapping "additional" notes back to the score
        # is difficult without a secondary, dedicated global tempo calculation.
        # Let's simplify and rely on the frontend to place them using raw time for now.
        for j, perf_note in enumerate(self.performance_notes):
            if j not in perf_in_path or j in additional_perf_indices:
                perf_note.match_type = "additional"
                perf_note.error_category = "additional"
                perf_note.error_cost = self.weights["insertion_penalty"]

    def _assign_error_category(
        self, note: Note, expected_duration: float
    ) -> None:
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

    def visualize(
        self,
        figsize: Tuple[int, int] = (16, 10),
        resolution: int = 24,
        save_path: Optional[str] = None,
    ) -> None:
        """
        Visualize the analyzed performance using matplotlib (pianoroll-style).

        Shows the reference and performance tracks side by side, with performance notes
        colored based on their error_category (or 'additional' status).

        Args:
            figsize: Figure size as (width, height) in inches
            resolution: Time resolution (ticks per quarter note) for the pianoroll
            save_path: Optional path to save the figure. If None, displays interactively.

        Raises:
            ImportError: If matplotlib is not installed
        """
        if not MATPLOTLIB_AVAILABLE:
            raise ImportError(
                "matplotlib is required for visualization. "
                "Install with: pip install matplotlib"
            )

        # Color mapping for error categories
        error_colors = {
            "very_early": "#00008B",  # Dark blue
            "early_3": "#0000FF",  # Blue
            "early_1": "#9999FF",  # Light blue
            "neutral": "#00FF00",  # Green
            "late_1": "#FF9999",  # Light red
            "late_3": "#FF0000",  # Red
            "very_late": "#8B0000",  # Dark red
            "missed": "#808080",  # Gray
            "additional": "#FF9800",  # Orange
            "unaligned": "#CCCCCC",  # Light gray
        }

        # Find the time range
        all_notes = self.reference_notes + self.performance_notes
        if not all_notes:
            logger.warning("No notes to visualize")
            return

        # Align times: subtract the first performance note's start_time from all performance notes
        perf_time_offset = 0.0
        if self.performance_notes:
            perf_time_offset = self.performance_notes[0].start_time

        # Also align reference to start at 0 for proper comparison
        ref_time_offset = 0.0
        if self.reference_notes:
            ref_time_offset = self.reference_notes[0].start_time

        # Calculate aligned times
        aligned_ref_times = [
            (
                note.start_time - ref_time_offset,
                note.end_time - ref_time_offset,
            )
            for note in self.reference_notes
        ]
        aligned_perf_times = [
            (
                note.start_time - perf_time_offset,
                note.end_time - perf_time_offset,
            )
            for note in self.performance_notes
        ]

        # Find the maximum time after alignment
        max_time = 0.0
        if aligned_ref_times:
            max_time = max(
                max_time, max(end_time for _, end_time in aligned_ref_times)
            )
        if aligned_perf_times:
            max_time = max(
                max_time, max(end_time for _, end_time in aligned_perf_times)
            )

        min_pitch = min(note.pitch for note in all_notes)
        max_pitch = max(note.pitch for note in all_notes)

        # Expand pitch range slightly for better visualization
        min_pitch = max(0, min_pitch - 5)
        max_pitch = min(127, max_pitch + 5)
        num_pitches = max_pitch - min_pitch + 1

        # Convert time to ticks
        ticks_per_second = (
            resolution * 2
        )  # Assuming 120 BPM (2 beats per second)
        total_ticks = int(max_time * ticks_per_second) + 1

        # Create pianoroll arrays (time x pitch)
        ref_pianoroll = np.zeros((total_ticks, 128), dtype=np.uint8)
        perf_pianoroll = np.zeros((total_ticks, 128), dtype=np.uint8)
        perf_colors = np.zeros(
            (total_ticks, 128, 3), dtype=np.float32
        )  # RGB colors

        # Fill reference pianoroll (gray) with aligned times
        for note, (aligned_start, aligned_end) in zip(
            self.reference_notes, aligned_ref_times
        ):
            start_tick = int(aligned_start * ticks_per_second)
            end_tick = int(aligned_end * ticks_per_second)
            # Ensure ticks are within bounds
            start_tick = max(0, min(start_tick, total_ticks - 1))
            end_tick = max(start_tick + 1, min(end_tick, total_ticks))
            ref_pianoroll[start_tick:end_tick, note.pitch] = 100

        # Fill performance pianoroll with colors based on error_category (aligned times)
        for note, (aligned_start, aligned_end) in zip(
            self.performance_notes, aligned_perf_times
        ):
            start_tick = int(aligned_start * ticks_per_second)
            end_tick = int(aligned_end * ticks_per_second)
            # Ensure ticks are within bounds
            start_tick = max(0, min(start_tick, total_ticks - 1))
            end_tick = max(start_tick + 1, min(end_tick, total_ticks))

            # Determine color
            if note.match_type == "additional":
                color_name = "additional"
            else:
                color_name = note.error_category or "unaligned"

            color_hex = error_colors.get(color_name, "#CCCCCC")
            # Convert hex to RGB (0-1 range)
            color_rgb = tuple(
                int(color_hex[i : i + 2], 16) / 255.0 for i in (1, 3, 5)
            )

            # Fill the note region
            perf_pianoroll[start_tick:end_tick, note.pitch] = 100
            perf_colors[start_tick:end_tick, note.pitch] = color_rgb

        # Create figure with two subplots
        fig, (ax1, ax2) = plt.subplots(
            2, 1, figsize=figsize, sharex=True, sharey=True
        )

        # Plot reference (grayscale)
        ref_display = ref_pianoroll[:, min_pitch : max_pitch + 1].T
        ax1.imshow(
            ref_display,
            aspect="auto",
            origin="lower",
            cmap="gray_r",
            interpolation="nearest",
            vmin=0,
            vmax=100,
        )
        ax1.set_title("Reference Score", fontsize=14, fontweight="bold")
        ax1.set_ylabel("MIDI Pitch", fontsize=12)
        ax1.set_yticks(range(0, num_pitches, 12))
        ax1.set_yticklabels([min_pitch + i for i in range(0, num_pitches, 12)])

        # Plot performance (colored)
        perf_display = perf_pianoroll[:, min_pitch : max_pitch + 1].T
        perf_colors_display = perf_colors[
            :, min_pitch : max_pitch + 1, :
        ].transpose(1, 0, 2)

        # Create a colored image by blending the pianoroll with colors
        perf_colored = np.zeros((num_pitches, total_ticks, 3))
        for i in range(num_pitches):
            for j in range(total_ticks):
                if perf_display[i, j] > 0:
                    perf_colored[i, j] = perf_colors_display[i, j]
                else:
                    perf_colored[i, j] = [1.0, 1.0, 1.0]  # White background

        ax2.imshow(
            perf_colored,
            aspect="auto",
            origin="lower",
            interpolation="nearest",
        )
        ax2.set_title(
            "Performance (Colored by Error Category)",
            fontsize=14,
            fontweight="bold",
        )
        ax2.set_xlabel("Time (ticks)", fontsize=12)
        ax2.set_ylabel("MIDI Pitch", fontsize=12)
        ax2.set_yticks(range(0, num_pitches, 12))
        ax2.set_yticklabels([min_pitch + i for i in range(0, num_pitches, 12)])

        # Convert x-axis from ticks to seconds
        tick_positions = ax2.get_xticks()
        time_labels = [
            f"{tick / ticks_per_second:.1f}" for tick in tick_positions
        ]
        ax2.set_xticklabels(time_labels)
        ax1.set_xlabel("Time (seconds)", fontsize=12)

        # Add legend
        from matplotlib.patches import Patch

        legend_elements = [
            Patch(facecolor=error_colors["very_early"], label="Very Early"),
            Patch(facecolor=error_colors["early_3"], label="Early (3)"),
            Patch(facecolor=error_colors["early_1"], label="Early (1)"),
            Patch(facecolor=error_colors["neutral"], label="Neutral"),
            Patch(facecolor=error_colors["late_1"], label="Late (1)"),
            Patch(facecolor=error_colors["late_3"], label="Late (3)"),
            Patch(facecolor=error_colors["very_late"], label="Very Late"),
            Patch(facecolor=error_colors["additional"], label="Additional"),
            Patch(facecolor=error_colors["missed"], label="Missed"),
        ]
        fig.legend(
            handles=legend_elements, loc="upper right", ncol=3, fontsize=10
        )

        plt.tight_layout()

        if save_path:
            # Determine format from file extension, default to PNG
            file_ext = Path(save_path).suffix.lower()
            format_map = {
                ".svg": "svg",
                ".png": "png",
                ".pdf": "pdf",
                ".jpg": "jpeg",
                ".jpeg": "jpeg",
            }
            file_format = format_map.get(file_ext, "png")
            plt.savefig(
                save_path, dpi=150, bbox_inches="tight", format=file_format
            )
            logger.info("Visualization saved to %s", save_path)
            plt.close()
        else:
            plt.show()

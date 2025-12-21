from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np

from .common import get_logger
from .dtw import calculate_pitch_dtw_score
from .load_midi import load_midi_notes
from .note import Note
from .library_manager import get_reference_by_id 
from .session_manager import get_session_by_id


try:
    import plotly.graph_objects as go
    from plotly.colors import qualitative
    from plotly.subplots import make_subplots

    PLOTLY_AVAILABLE = True
except ImportError:
    PLOTLY_AVAILABLE = False

logger = get_logger(__name__)


class Performance:
    """Represents the complete analysis of a performance against a reference score."""

    # Thresholds: Fraction of expected duration (e.g., 0.15 = 15% error)
    TIMING_THRESHOLDS = {
        "---": 0.40,
        "--": 0.25,
        "-": 0.10,
        "0": 0.00,
        "+": 0.10,
        "++": 0.25,
        "+++": 0.40,
    }


    PITCH_THRESHOLDS = {
        "---": 3,
        "--": 2,
        "-": 1,
        "0": 0,
        "+": 1,
        "++": 2,
        "+++": 3,
    }

    LOCAL_PRED_WINDOW = 9

    def __init__(
        self,
        ref_id: int = None,
        session_id: int = None,
        perf_notes: List[Note] = None,
        start_idx: int = None,
        end_idx: int = None,
        reference_notes: List[Note] = None,
        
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


        if session_id is not None:
            # TODO: For now this is useless code, we need to get the session from the database?
            session = get_session_by_id(None, session_id)
        if perf_notes is not None:
            self.performance_notes: List[Note] = perf_notes
        # elif start_idx is not None and end_idx is not None:
        #     self.performance_notes: List[Note] = session.get_note_range(start_idx, end_idx)
        else:
            raise ValueError(
                "Must provide perf_notes"
            ) # TODO: add support for getting notes from session using start_idx and end_idx
            
        if reference_notes is not None:
            self.reference_notes: List[Note] = reference_notes

        self.alignment_score: float = 0.0
        self.alignment_path: List[Tuple[int, int]] = None
        self.weights: Dict[str, float] = {
        "pitch_mismatch": 2.0,
        "timing_mismatch": 0.2,
        "duration_mismatch": 0.5,
        "velocity_mismatch": 0.1,
        "deletion_penalty": 10.0,   # Missed Reference (Vertical)
        "insertion_penalty": 0.5,   # Extra Performance (Horizontal)
    }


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
        next_ratios = []
        last_ratios = []
        for ref_note, perf_note in history:
            
            ref_dur = ref_note.duration
            perf_dur = perf_note.duration
            ref_next_offset = ref_note.next_time_offset
            perf_next_offset = perf_note.next_time_offset
            ref_last_offset = ref_note.previous_time_offset
            perf_last_offset = perf_note.previous_time_offset

            # Avoid division by zero for infinitesimally short notes
            if ref_dur > 1e-6:
                ratios.append(perf_dur / ref_dur)
            else:
                # If reference duration is zero, assume ratio of 1.0
                ratios.append(1.0)
            if ref_next_offset > 1e-6:
                next_ratios.append(perf_next_offset / ref_next_offset)
            else:
                next_ratios.append(1.0)
            if ref_last_offset > 1e-6:
                last_ratios.append(perf_last_offset / ref_last_offset)
            else:
                last_ratios.append(1.0)

        all_offset_ratios = next_ratios + last_ratios
        # Need at least 3 ratios to meaningfully filter outliers
        if len(ratios) < 3:
            return np.mean(all_offset_ratios)

        # Calculate mean and standard deviation
        mean_ratio = np.mean(all_offset_ratios)
        std_ratio = np.std(all_offset_ratios)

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
        # Convert to numpy array for indexing
        alignment_path_array = np.array(self.alignment_path)
        valid_mask = (alignment_path_array[:, 0] >= 0) & (
            alignment_path_array[:, 1] >= 0
        )
        matched_indices = alignment_path_array[valid_mask]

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
                    if p_idx > len(self.performance_notes):
                        print(f"Performance note index {p_idx} out of range for performance notes length {len(self.performance_notes)}")
                        #throw an error
                        raise ValueError(f"Performance note index {p_idx} out of range for performance notes length {len(self.performance_notes)}")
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
                perf_note.pitch_error_category = self._assign_pitch_error_category(perf_note, attribute="pitch_mismatch_error")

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
                #TODO: remove error_category entirely once this update is done
                perf_note.error_category = self._assign_timing_error_category(perf_note, D_expected)
                perf_note.timing_error_category = perf_note.error_category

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
                duration_error = perf_note.duration - D_expected
                duration_cost = (
                    duration_error
                    / D_expected
                    * self.weights["duration_mismatch"]
                )
                #TODO: Add dynamics error: use velocity_mismatch and smooth with second derivative of velocity?
                # TODO: Do we also need to be calculating this cost twice!?!?
                perf_note.duration_error = duration_error  # Store absolute error (not normalized)
                perf_note.duration_error_category = self._assign_timing_error_category(perf_note, D_expected, attribute="duration_error")

                perf_note.dynamic_jerkiness = 0.0  # Placeholder for now TODO: calculate dynamics jerkiness 
                perf_note.pitch_mismatch_error
                perf_note.error_cost = timing_cost + pitch_cost + duration_cost
                ref_note.mapped_start_time = perf_note.start_time


                # --- Update Prediction for the NEXT matched note (n+1) ---
                T_perf_last_matched_start = perf_note.start_time
                D_ref_last_matched = ref_note.duration
                O_ref_last_matched = ref_note.next_time_offset

                # Calculate new alpha based on the history *including* the current note
                alpha_next = self._get_local_tempo_ratio(
                    matched_notes_data, i + 1
                ) # TODO: Should we just re-use alpha_avg to avoid extra computation?

                # 
                T_perf_predicted_next = (
                    T_perf_last_matched_start + O_ref_last_matched * alpha_next
                )

            else:  # Missed or Additional notes handling (simplified)
                # Note: Handling missed/additional notes in this iterative model requires
                # a decision on how they affect the prediction state.
                # TODO: handle this case, do we need to add a new "missed" note to the performance notes?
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

        for j, perf_note in enumerate(self.performance_notes):
            if j not in perf_in_path or j in additional_perf_indices:
                perf_note.match_type = "additional"
                perf_note.error_category = "additional"
                perf_note.error_cost = self.weights["insertion_penalty"]

    def _assign_pitch_error_category(
        self, note: Note, attribute: str = "pitch_mismatch_error"
    ) -> str:
        """Categorizes the timing error into buckets."""

        # Calculate relative error (percentage of note duration)
        rel_error = note.__getattribute__(attribute)
        abs_err = abs(rel_error)

        cat = "0"

        if rel_error < 0:  # Early
            if abs_err >= self.PITCH_THRESHOLDS["---"]:
                cat = "---"
            elif abs_err >= self.PITCH_THRESHOLDS["--"]:
                cat = "--"
            elif abs_err >= self.PITCH_THRESHOLDS["-"]:
                cat = "-"
        else:  # Late
            if abs_err >= self.PITCH_THRESHOLDS["+++"]:
                cat = "+++"
            elif abs_err >= self.PITCH_THRESHOLDS["++"]:
                cat = "++"
            elif abs_err >= self.PITCH_THRESHOLDS["+"]:
                cat = "+"

        return cat

    def _assign_timing_error_category(
        self, note: Note, expected_duration: float, attribute: str = "signed_timing_error"
    ) -> str:
        """Categorizes the timing error into buckets."""

        # Calculate relative error (percentage of note duration)
        rel_error = note.__getattribute__(attribute) / expected_duration
        abs_err = abs(rel_error)

        cat = "0"

        if rel_error < 0:  # Early
            if abs_err >= self.TIMING_THRESHOLDS["---"]:
                cat = "---"
            elif abs_err >= self.TIMING_THRESHOLDS["--"]:
                cat = "--"
            elif abs_err >= self.TIMING_THRESHOLDS["-"]:
                cat = "-"
        else:  # Late
            if abs_err >= self.TIMING_THRESHOLDS["+++"]:
                cat = "+++"
            elif abs_err >= self.TIMING_THRESHOLDS["++"]:
                cat = "++"
            elif abs_err >= self.TIMING_THRESHOLDS["+"]:
                cat = "+"

        return cat

    def visualize(
        self,
        figsize: Tuple[int, int] = (16, 10),
        resolution: int = 24,
        save_path: Optional[str] = None,
    ) -> None:
        """
        Visualize the analyzed performance using Plotly (interactive piano-roll).

        Shows the reference and performance tracks side by side, with performance notes
        colored based on their error_category (or 'additional' status). Plotly provides
        built-in zoom/pan for closer inspection.

        Args:
            figsize: Figure size as (width, height) in inches
            resolution: Time resolution (ticks per quarter note) for the pianoroll
            save_path: Optional path to save the figure. If None, displays interactively.

        Raises:
            ImportError: If plotly is not installed
        """
        if not PLOTLY_AVAILABLE:
            raise ImportError(
                "plotly is required for visualization. "
                "Install with: pip install plotly"
            )

        # Color mapping for error categories (colorblind-friendly)
        palette = qualitative.Safe
        error_colors = {
            "---": palette[0],   # navy
            "--": palette[1],      # blue
            "-": palette[2],      # teal
            "0": palette[3],      # green
            "+": palette[5],       # orange
            "++": palette[6],       # red
            "+++": palette[7],    # dark red
            "missed": "#7f7f7f",        # gray
            "additional": palette[4],   # gold
            "unaligned": "#c0c0c0",     # light gray
        }

        # Early exit if nothing to draw
        all_notes = self.reference_notes + self.performance_notes
        if not all_notes:
            logger.warning("No notes to visualize")
            return

        # Align times: subtract starting offsets for cleaner display
        perf_time_offset = self.performance_notes[0].start_time if self.performance_notes else 0.0
        ref_time_offset = self.reference_notes[0].start_time if self.reference_notes else 0.0

        aligned_ref_times = [
            (note.start_time - ref_time_offset, note.end_time - ref_time_offset)
            for note in self.reference_notes
        ]
        aligned_perf_times = [
            (note.start_time - perf_time_offset, note.end_time - perf_time_offset)
            for note in self.performance_notes
        ]

        # Determine ranges
        max_time = 0.0
        if aligned_ref_times:
            max_time = max(max_time, max(end for _, end in aligned_ref_times))
        if aligned_perf_times:
            max_time = max(max_time, max(end for _, end in aligned_perf_times))

        min_pitch = max(0, min(note.pitch for note in all_notes) - 5)
        max_pitch = min(127, max(note.pitch for note in all_notes) + 5)

        # Use resolution to suggest sensible x-axis tick spacing (defaults to ~0.5s)
        ticks_per_second = resolution * 2  # assuming 120 BPM (2 beats per second)
        seconds_per_tick = 1.0 / ticks_per_second if ticks_per_second else 0.0
        suggested_dtick = max(seconds_per_tick * resolution, 0.1)

        # Helper to build polyline data per trace (None separates segments)
        def _segmentize(notes: List[Note], aligned_times: List[Tuple[float, float]]):
            xs, ys = [], []
            for note, (start, end) in zip(notes, aligned_times):
                xs.extend([start, end, None])
                ys.extend([note.pitch, note.pitch, None])
            return xs, ys

        # Reference trace (single color)
        ref_x, ref_y = _segmentize(self.reference_notes, aligned_ref_times)

        # Performance traces grouped by error category for a clearer legend
        category_traces: Dict[str, Dict[str, List[float]]] = defaultdict(
            lambda: {"x": [], "y": []}
        )
        for note, (start, end) in zip(self.performance_notes, aligned_perf_times):
            category = (
                "additional"
                if note.match_type == "additional"
                else (note.error_category or "unaligned")
            )
            category_traces[category]["x"].extend([start, end, None])
            category_traces[category]["y"].extend([note.pitch, note.pitch, None])

        # Build figure with two stacked plots
        fig = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            subplot_titles=("Reference Score", "Performance (Colored by Error Category)"),
        )

        fig.add_trace(
            go.Scattergl(
                x=ref_x,
                y=ref_y,
                mode="lines",
                line=dict(color="#555555", width=6),
                name="Reference",
                hoverinfo="x+y",
            ),
            row=1,
            col=1,
        )

        # Add one trace per category for performance notes
        for cat, data in category_traces.items():
            fig.add_trace(
                go.Scattergl(
                    x=data["x"],
                    y=data["y"],
                    mode="lines",
                    line=dict(color=error_colors.get(cat, "#c0c0c0"), width=6),
                    name=cat.replace("_", " ").title(),
                    hoverinfo="x+y",
                ),
                row=2,
                col=1,
            )

        # Layout and axes
        fig.update_layout(
            height=600,
            width=figsize[0] * 60,  # approximate inches->pixels
            title="Performance Analysis",
            template="plotly_white",
            legend_title_text="Legend",
            hovermode="closest",
            margin=dict(t=80, b=40, l=60, r=30),
        )

        fig.update_xaxes(title_text="Time (seconds)", row=2, col=1, range=[0, max_time * 1.05])
        fig.update_yaxes(title_text="MIDI Pitch", range=[min_pitch, max_pitch], row=1, col=1)
        fig.update_yaxes(title_text="MIDI Pitch", range=[min_pitch, max_pitch], row=2, col=1)
        fig.update_xaxes(dtick=suggested_dtick, row=1, col=1)
        fig.update_xaxes(dtick=suggested_dtick, row=2, col=1)

        # Save or display
        if save_path:
            file_ext = Path(save_path).suffix.lower()
            if file_ext in {".html", ".htm", ""}:
                fig.write_html(save_path or "performance.html", include_plotlyjs="cdn")
                logger.info("Interactive visualization saved to %s", save_path)
            else:
                try:
                    fig.write_image(save_path)
                    logger.info("Visualization saved to %s", save_path)
                except Exception as exc:  # kaleido might be missing
                    raise RuntimeError(
                        f"Unable to save image to {save_path}. "
                        "Install kaleido (pip install -U kaleido) for static exports."
                    ) from exc
        else:
            fig.show()

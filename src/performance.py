from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .alignmentResult import AlignmentResult
from .common import get_logger
from .note import Note

try:
    import plotly.graph_objects as go
    from plotly.colors import qualitative
    from plotly.subplots import make_subplots

    PLOTLY_AVAILABLE = True
except ImportError:
    PLOTLY_AVAILABLE = False

logger = get_logger(__name__)


@dataclass
class MatchResolution:
    ref_to_perf: dict[int, int]
    additional_perf_indices: set[int]
    perf_in_path: set[int]
    matched_notes_data: list[tuple["Note", "Note"] | None]


@dataclass
class PredictionState:
    # t_perf_predicted_next: float | None
    # t_perf_last_matched_start: float
    t_perf_anchor: float | None
    ref_start_anchor: float | None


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
        perf_notes: list[Note] = None,
        start_idx: int = None,
        end_idx: int = None,
        reference_notes: list[Note] = None,
        alignment_result: AlignmentResult = None,
    ) -> None:
        """
        Initialize Performance with either file paths or Note lists.

        Args:
            reference_path: Path to reference MIDI file (if not using reference_notes)
            performance_path: Path to performance MIDI file (if not using performance_notes)
            reference_notes: List of Note objects for reference (if not using reference_path)
            performance_notes: List of Note objects for performance (if not using performance_path)
            alignment_result: Optional AlignmentResult object containing path and scores
        """
        if ref_id is not None:
            self.ref_id: int = ref_id
        elif alignment_result is not None:
            self.ref_id = alignment_result.ref_id
        else:
            raise ValueError("Must provide ref_id or alignment_result")

        if perf_notes is not None:
            self.performance_notes: list[Note] = perf_notes
        else:
            raise ValueError("Must provide perf_notes")

        if reference_notes is not None:
            self.reference_notes: list[Note] = reference_notes

        self.start_idx = (
            start_idx
            if start_idx is not None
            else (alignment_result.perf_start if alignment_result else -1)
        )
        self.end_idx = (
            end_idx
            if end_idx is not None
            else (alignment_result.perf_end if alignment_result else -1)
        )

        self.alignment_result = alignment_result or AlignmentResult.invalid()

        self.weights: dict[str, float] = {
            "pitch_mismatch": 2.0,
            "timing_mismatch": 0.2,
            "duration_mismatch": 0.5,
            "velocity_mismatch": 0.1,
            "deletion_penalty": 10.0,  # Missed Reference (Vertical)
            "insertion_penalty": 0.5,  # Extra Performance (Horizontal)
        }

    @property
    def alignment_score(self) -> float:
        return self.alignment_result.cost

    @property
    def alignment_path(self) -> list[tuple[int, int]]:
        return (
            self.alignment_result.translate_path_to_slice()
            if self.alignment_result.path
            else None
        )

    # Forwarding properties for statistics stored in alignment_result
    @property
    def num_right_notes(self) -> int:
        return self.alignment_result.num_right_notes

    @property
    def percent_right_notes(self) -> float:
        return self.alignment_result.percent_right_notes

    @property
    def num_wrong_notes(self) -> int:
        return self.alignment_result.num_wrong_notes

    @property
    def num_extra_notes(self) -> int:
        return self.alignment_result.num_extra_notes

    @property
    def num_missed_notes(self) -> int:
        return self.alignment_result.num_missed_notes

    @property
    def notes_per_second(self) -> float:
        return self.alignment_result.notes_per_second

    @property
    def togetherness_score(self) -> float:
        return self.alignment_result.togetherness_score

    @property
    def avg_absolute_duration_error(self) -> float:
        return self.alignment_result.avg_absolute_duration_error

    @property
    def avg_absolute_tempo_evenness(self) -> float:
        return self.alignment_result.avg_absolute_tempo_evenness

    @property
    def avg_absolute_dynamic_jerkiness(self) -> float:
        return self.alignment_result.avg_absolute_dynamic_jerkiness

    @property
    def average_onset_error(self) -> float:
        return self.alignment_result.average_onset_error

    @property
    def timing_stats(self) -> dict[str, float]:
        return self.alignment_result.detailed_stats.get("timing_stats", {})

    @property
    def dynamics_stats(self) -> dict[str, float]:
        return self.alignment_result.detailed_stats.get("dynamics_stats", {})

    @property
    def evenness_stats(self) -> dict[str, float]:
        return self.alignment_result.detailed_stats.get("evenness_stats", {})

    @property
    def velocity_stats(self) -> dict[str, float]:
        return self.alignment_result.detailed_stats.get("velocity_stats", {})

    @property
    def duration_stats(self) -> dict[str, float]:
        return self.alignment_result.detailed_stats.get("duration_stats", {})

    def _calculate_detailed_stats(self, values: list[float]) -> dict[str, float]:
        """Calculates mean, median, std, min, and max for a list of values."""
        if not values:
            return {
                "mean": 0.0,
                "median": 0.0,
                "std": 0.0,
                "min": 0.0,
                "max": 0.0,
            }

        return {
            "mean": float(np.mean(values)),
            "median": float(np.median(values)),
            "std": float(np.std(values)),
            "min": float(np.min(values)),
            "max": float(np.max(values)),
        }

    def _get_local_window_stats(self, history, current_idx):
        start = max(0, current_idx - self.LOCAL_PRED_WINDOW)
        # Get all previous matched notes in window
        window = [p for p in history[start:current_idx] if p is not None]
        
        if len(window) < 2:
            return 1.0, 0.0, 64.0, 0.0, 0.0 # Default velocity to middle MIDI (64)

        # Extract Data
        ref_onsets = np.array([p[0].start_time for p in window])
        perf_onsets = np.array([p[1].start_time for p in window])
        perf_vels = np.array([p[1].velocity for p in window])

        # --- TEMPO (Reference-Dependent) ---
        ref_span = ref_onsets[-1] - ref_onsets[0]
        perf_span = perf_onsets[-1] - perf_onsets[0]
        alpha = perf_span / ref_span if ref_span > 1e-6 else 1.0

        ref_iois = np.diff(ref_onsets)
        perf_iois = np.diff(perf_onsets)
        valid = ref_iois > 1e-6
        tempo_std = np.std(perf_iois[valid] / ref_iois[valid]) if np.any(valid) else 0.0

        # --- DYNAMICS (Performance-Only) ---
        # 1. Evenness: How much does velocity vary in this local section?
        vel_std = np.std(perf_vels)
        
        # 2. Predicted Velocity: Moving average of the performance
        vel_mean = np.mean(perf_vels)

        # 3. Jerkiness: Second derivative (Change in the change of velocity)
        # This detects "spikes" in volume better than a simple average.
        if len(perf_vels) >= 3:
            # np.diff twice gives the second derivative
            jerk = np.mean(np.abs(np.diff(perf_vels, n=2)))
        else:
            jerk = 0.0

        return alpha, tempo_std, vel_mean, vel_std, jerk

    #TODO: Replace with local window stats function above?
    def _get_local_tempo_ratio(
        self,
        matched_notes: list[tuple[Note, Note] | None],
        current_index: int,
    ) -> tuple[float, float]:
        """
        Calculates tempo ratio using Inter-Onset Intervals (IOI) and Total Span.
        
        Returns:
            mean_ratio: The ratio of the total temporal span (Performance / Reference).
            std_ratio: The standard deviation of individual IOI ratios (Evenness).
        """
        start_index = max(0, current_index - self.LOCAL_PRED_WINDOW)
        history = [pair for pair in matched_notes[start_index:current_index] if pair is not None]

        # Need at least two notes to calculate a span or an interval
        if len(history) < 2:
            return 1.0, 0.0

        # 1. Extract Onsets
        ref_onsets = np.array([p[0].start_time for p in history])
        perf_onsets = np.array([p[1].start_time for p in history])

        # 2. Calculate Total Span Ratio (The "Speed" Metric)
        ref_span = ref_onsets[-1] - ref_onsets[0]
        perf_span = perf_onsets[-1] - perf_onsets[0]

        # Avoid division by zero if all notes in window are on the same onset
        mean_ratio = perf_span / ref_span if ref_span > 1e-6 else 1.0

        # 3. Calculate Individual IOI Ratios (The "Evenness" Metric)
        ref_iois = np.diff(ref_onsets)
        perf_iois = np.diff(perf_onsets)

        # Filter out simultaneous notes (chords) in the reference to avoid Inf/NaN
        valid_mask = ref_iois > 1e-6
        if not np.any(valid_mask):
            return mean_ratio, 0.0

        ioi_ratios = perf_iois[valid_mask] / ref_iois[valid_mask]

        # 4. Filter Outliers for Evenness calculation
        # We use a 2-sigma filter to remove accidental stumbles/mechanical errors
        if len(ioi_ratios) > 2:
            ioi_mean = np.mean(ioi_ratios)
            ioi_std = np.std(ioi_ratios)
            filtered_ioi = ioi_ratios[
                (ioi_ratios > ioi_mean - 2 * ioi_std) & 
                (ioi_ratios < ioi_mean + 2 * ioi_std)
            ]
            # Fallback to unfiltered if the filter strips everything
            raw_std = np.std(filtered_ioi) if len(filtered_ioi) > 0 else ioi_std
        else:
            raw_std = np.std(ioi_ratios)

        return float(mean_ratio), float(raw_std)

    def _get_local_dynamics_jerk(
        self,
        matched_notes: list[tuple[Note, Note] | None],
        current_index: int,
    ) -> float:
        """
        Calculates the 'jerk' (2nd derivative of velocity) leading up to the current note.
        Collapses chords in the history to single velocity averages.
        """
        start_index = max(0, current_index - self.LOCAL_PRED_WINDOW)

        # We only need the Performance notes from history
        perf_history = [
            pair[1]
            for pair in matched_notes[
                start_index : current_index + 1
            ]  # Include CURRENT note
            if pair is not None
        ]

        if len(perf_history) < 3:
            return 0.0

        # 1. Collapse Chords (Group by Start Time)
        # We create a mini time-series of (time, avg_velocity)
        time_series = []
        current_group = []
        current_start = -1.0

        for note in perf_history:
            # If this note is simultaneous with the previous one (tolerance check)
            if abs(note.start_time - current_start) < 0.05:
                current_group.append(note.velocity)
            else:
                # Commit previous group
                if current_group:
                    time_series.append(np.mean(current_group))
                # Start new group
                current_start = note.start_time
                current_group = [note.velocity]

        # Append final group
        if current_group:
            time_series.append(np.mean(current_group))

        if len(time_series) < 3:
            return 0.0

        # 2. Calculate 2nd Derivative on the last 3 data points
        # Jerk = (Vel_current - Vel_last) - (Vel_last - Vel_2nd_last)
        v_curr = time_series[-1]
        v_last = time_series[-2]
        v_prev = time_series[-3]

        velocity_jerk = abs((v_curr - v_last) - (v_last - v_prev))

        return velocity_jerk

    def _get_valid_matched_indices(self) -> np.ndarray | None:
        if self.alignment_path is None:
            logger.warning("No alignment path found, skipping local tempo analysis.")
            return

        alignment_path_array = np.array(self.alignment_path)
        valid_mask = (alignment_path_array[:, 0] >= 0) & (
            alignment_path_array[:, 1] >= 0
        )
        matched_indices = alignment_path_array[valid_mask]

        if len(matched_indices) < 2:
            print("Warning: Not enough matches for local tempo analysis.")
            return None

        return matched_indices

    def _resolve_primary_matches(
        self, matched_indices: np.ndarray
    ) -> tuple[dict[int, int], set[int]]:
        ref_to_perf_matches = defaultdict(list)
        for r_idx, p_idx in matched_indices:
            ref_to_perf_matches[r_idx].append(p_idx)

        ref_to_perf = {}
        additional_perf_indices = set()

        for r_idx, perf_indices in ref_to_perf_matches.items():
            if len(perf_indices) == 1:
                # Only one match, use it
                ref_to_perf[r_idx] = perf_indices[0]
            else:
                ref_note = self.reference_notes[r_idx]
                best_p_idx = None
                best_cost = float("inf")

                for p_idx in perf_indices:
                    if p_idx > len(self.performance_notes):
                        print(
                            f"Performance note index {p_idx} out of range for performance notes length {len(self.performance_notes)}"
                        )
                        # throw an error
                        raise ValueError(
                            f"Performance note index {p_idx} out of range for performance notes length {len(self.performance_notes)}"
                        )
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

                ref_to_perf[r_idx] = best_p_idx
                for p_idx in perf_indices:
                    if p_idx != best_p_idx:
                        additional_perf_indices.add(p_idx)

        return ref_to_perf, additional_perf_indices

    def _build_matched_notes_data(
        self, ref_to_perf: dict[int, int]
    ) -> list[tuple[Note, Note] | None]:
        matched_notes_data: list[tuple[Note, Note] | None] = []
        for i, ref_note in enumerate(self.reference_notes):
            if i in ref_to_perf:
                perf_note = self.performance_notes[ref_to_perf[i]]
                matched_notes_data.append((ref_note, perf_note))
            else:
                matched_notes_data.append(None)
        return matched_notes_data

    def _refine_local_match_candidates(
        self, resolution: MatchResolution
    ) -> MatchResolution:
        """Placeholder for future local rematch optimization."""
        return resolution

    def _process_reference_note(
        self,
        i: int,
        ref_note: Note,
        resolution: MatchResolution,
        state: PredictionState | None,
    ) -> PredictionState:
        if i in resolution.ref_to_perf:
            # --- Matched Note ---
            j = resolution.ref_to_perf[i]
            perf_note = self.performance_notes[j]

            # Tagging
            ref_note.match_type = "matched"
            perf_note.match_type = "matched"
            perf_note.ref_note_index = i
            perf_note.cluster_id = ref_note.cluster_id
            perf_note.pitch_mismatch_error = abs(ref_note.pitch - perf_note.pitch)
            perf_note.pitch_error_category = self._assign_pitch_error_category(
                perf_note, attribute="pitch_mismatch_error"
            )
            alpha, tempo_std, local_vel_mean, vel_std, vel_jerk = self._get_local_window_stats(
                    resolution.matched_notes_data, i
                )
            # --- ASSIGN METRICS ---
            perf_note.tempo_evenness = tempo_std
            #perf_note.dynamic_evenness = vel_std
            perf_note.dynamic_jerkiness = vel_jerk
            perf_note.dynamic_jerkiness_category = self._assign_dynamics_category(
                vel_jerk
            )

            # --- TIMING ERROR (The "Delta" Approach) ---
            if state is None:
                expected_onset = perf_note.start_time
            else:
                ref_ioi = ref_note.start_time - state.ref_start_anchor
                expected_onset = state.t_perf_anchor + (ref_ioi * alpha)

            # --- ERROR CALCULATION ---
            # Timing
            perf_note.signed_timing_error = perf_note.start_time - expected_onset
            
            # Duration (Scaled by tempo)
            expected_duration = ref_note.duration * alpha
            perf_note.duration_error = perf_note.duration - expected_duration
            perf_note.error_category = self._assign_timing_error_category(
                perf_note, expected_duration
            )
            perf_note.timing_error_category = perf_note.error_category
            #TODO: Add Velocity Error?: How far is THIS note from the local moving average?
            # This highlights "poking" notes without needing a dynamic reference.
            velocity_error = perf_note.velocity - local_vel_mean

            # --- COSTS ---
            norm_val = max(expected_duration, 0.05)
            
            timing_cost = (abs(perf_note.signed_timing_error) / norm_val) * self.weights["timing_mismatch"]
            duration_cost = (abs(perf_note.duration_error) / norm_val) * self.weights["duration_mismatch"]
            
            # Dynamics cost based on deviation from local moving average
            dynamics_cost = (abs(velocity_error) / 127.0) * self.weights["velocity_mismatch"]
            pitch_cost = perf_note.pitch_mismatch_error * self.weights["pitch_mismatch"]
            perf_note.error_cost = timing_cost + duration_cost + dynamics_cost

            perf_note.duration_error_category = self._assign_timing_error_category(
                perf_note, expected_duration, attribute="duration_error"
            )

            perf_note.error_cost = timing_cost + pitch_cost + duration_cost
            ref_note.mapped_start_time = perf_note.start_time

            return PredictionState(
                t_perf_anchor=perf_note.start_time,
                ref_start_anchor=ref_note.start_time
            )

        # Missed or Additional notes handling (simplified)
        # Note: Handling missed/additional notes in this iterative model requires
        # a decision on how they affect the prediction state.
        # TODO: handle this case, do we need to add a new "missed" note to the performance notes?
        ref_note.match_type = "missed"
        ref_note.error_category = "missed"
        ref_note.error_cost = self.weights["deletion_penalty"]

        return state

    def _mark_additional_performance_notes(self, resolution: MatchResolution) -> None:
        for j, perf_note in enumerate(self.performance_notes):
            if j not in resolution.perf_in_path or j in resolution.additional_perf_indices:
                perf_note.match_type = "additional"
                perf_note.error_category = "additional"
                perf_note.error_cost = self.weights["insertion_penalty"]

    def process_dtw_results(self) -> None:
        """Calculates tempo-relative errors using a local, predictive model."""
        matched_indices = self._get_valid_matched_indices()
        if matched_indices is None:
            return

        ref_to_perf, additional_perf_indices = self._resolve_primary_matches(
            matched_indices
        )
        resolution = MatchResolution(
            ref_to_perf=ref_to_perf,
            additional_perf_indices=additional_perf_indices,
            perf_in_path=set(ref_to_perf.values()),
            matched_notes_data=self._build_matched_notes_data(ref_to_perf),
        )

        # Future hook: keep this call immediately after matched_notes_data construction.
        resolution = self._refine_local_match_candidates(resolution)

        state = None
        for i, ref_note in enumerate(self.reference_notes):
            state = self._process_reference_note(i, ref_note, resolution, state)

        self._mark_additional_performance_notes(resolution)

        # Calculate statistics after processing results
        self.calculate_statistics()

    def calculate_statistics(self) -> None:
        """Calculates overall and aligned performance statistics."""
        # 1. Overall Statistics (All Performance Notes)
        num_perf = len(self.performance_notes)
        if num_perf == 0:
            return

        right_notes = [
            n
            for n in self.performance_notes
            if n.match_type == "matched" and n.pitch_mismatch_error == 0
        ]
        wrong_notes = [
            n
            for n in self.performance_notes
            if n.match_type == "matched" and n.pitch_mismatch_error > 0
        ]
        extra_notes = [
            n for n in self.performance_notes if n.match_type == "additional"
        ]
        missed_notes = [
            n
            for n in self.reference_notes
            if getattr(n, "match_type", None) == "missed"
        ]

        self.alignment_result.num_right_notes = len(right_notes)
        self.alignment_result.percent_right_notes = (
            (self.alignment_result.num_right_notes / (num_perf + len(missed_notes)))
            * 100.0
            if num_perf > 0
            else 0.0
        )
        self.alignment_result.num_wrong_notes = len(wrong_notes)
        self.alignment_result.num_extra_notes = len(extra_notes)
        self.alignment_result.num_missed_notes = len(missed_notes)

        # Helper counts for API
        self.alignment_result.matched_count = (
            self.alignment_result.num_right_notes
            + self.alignment_result.num_wrong_notes
        )
        self.alignment_result.missed_count = self.alignment_result.num_missed_notes
        self.alignment_result.additional_count = self.alignment_result.num_extra_notes

        duration = (
            self.performance_notes[-1].end_time - self.performance_notes[0].start_time
        )
        self.alignment_result.notes_per_second = (
            num_perf / duration if duration > 0.05 else 0.0
        )

        # Set time boundaries
        self.alignment_result.start_time = float(self.performance_notes[0].start_time)
        self.alignment_result.end_time = float(self.performance_notes[-1].end_time)

        # 2. Togetherness Score (All Aligned Notes in Clusters)
        # Group by cluster_id
        clusters = defaultdict(list)
        for n in self.performance_notes:
            if n.match_type == "matched" and n.cluster_id >= 0:
                clusters[n.cluster_id].append(n.start_time)

        all_diffs = []
        for start_times in clusters.values():
            if len(start_times) > 1:
                mean_start = np.mean(start_times)
                for st in start_times:
                    all_diffs.append(abs(st - mean_start))

        self.alignment_result.togetherness_score = (
            float(np.mean(all_diffs)) if all_diffs else 0.0
        )

        # 3. Aligned Statistics (Only Aligned Performance Notes)
        aligned_notes = [n for n in self.performance_notes if n.match_type == "matched"]
        if aligned_notes:
            self.alignment_result.avg_absolute_duration_error = float(
                np.mean([abs(n.duration_error) for n in aligned_notes])
            )
            self.alignment_result.avg_absolute_tempo_evenness = float(
                np.mean([abs(n.tempo_evenness) for n in aligned_notes])
            )
            self.alignment_result.avg_absolute_dynamic_jerkiness = float(
                np.mean([abs(n.dynamic_jerkiness) for n in aligned_notes])
            )
            self.alignment_result.average_onset_error = float(
                np.mean([abs(n.signed_timing_error) for n in aligned_notes])
            )

            # Detailed stats
            timing_stats = self._calculate_detailed_stats(
                [n.signed_timing_error for n in aligned_notes]
            )
            dynamics_stats = self._calculate_detailed_stats(
                [n.dynamic_jerkiness for n in aligned_notes]
            )
            evenness_stats = self._calculate_detailed_stats(
                [n.tempo_evenness for n in aligned_notes]
            )
            duration_stats = self._calculate_detailed_stats(
                [n.duration_error for n in aligned_notes]
            )
        else:
            self.alignment_result.avg_absolute_duration_error = 0.0
            self.alignment_result.avg_absolute_tempo_evenness = 0.0
            self.alignment_result.avg_absolute_dynamic_jerkiness = 0.0
            self.alignment_result.average_onset_error = 0.0

            empty_stats = {
                "mean": 0.0,
                "median": 0.0,
                "std": 0.0,
                "min": 0.0,
                "max": 0.0,
            }
            timing_stats = empty_stats
            dynamics_stats = empty_stats
            evenness_stats = empty_stats
            duration_stats = empty_stats

        # Velocity stats (all performance notes)
        velocity_stats = self._calculate_detailed_stats(
            [n.velocity for n in self.performance_notes]
        )

        # Update AlignmentResult
        self.alignment_result.num_notes = num_perf
        self.alignment_result.normalized_dtw_cost = (
            self.alignment_result.normalized_cost
        )
        self.alignment_result.detailed_stats = {
            "timing_stats": timing_stats,
            "dynamics_stats": dynamics_stats,
            "evenness_stats": evenness_stats,
            "velocity_stats": velocity_stats,
            "duration_stats": duration_stats,
        }

    def _assign_tempo_error_category(self, std_dev: float) -> str:
        cat = "0"
        if std_dev < 0.0:
            val = abs(std_dev)
            if val >= 0.10:
                cat = "-"
            elif val >= 0.25:
                cat = "--"
            elif val >= 0.40:
                cat = "---"
        else:
            if std_dev >= 0.10:
                cat = "+"
            elif std_dev >= 0.25:
                cat = "++"
            elif std_dev >= 0.40:
                cat = "+++"
        return cat

    def _assign_dynamics_category(self, dyn_jerk: float) -> str:
        cat = "0"
        if dyn_jerk < 0:
            val = abs(dyn_jerk)
            if val >= 5:
                cat = "-"
            elif val >= 15:
                cat = "--"
            elif val > 25:
                cat = "---"
        else:
            if dyn_jerk >= 5:
                cat = "+"
            elif dyn_jerk >= 15:
                cat = "++"
            elif dyn_jerk > 25:
                cat = "+++"
        return cat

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
        self,
        note: Note,
        expected_duration: float,
        attribute: str = "signed_timing_error",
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

    def visualize(  # noqa: C901
        self,
        figsize: tuple[int, int] = (16, 10),
        resolution: int = 24,
        save_path: str | None = None,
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
                "plotly is required for visualization. Install with: pip install plotly"
            )

        # Color mapping for error categories (colorblind-friendly)
        palette = qualitative.Safe
        error_colors = {
            "---": palette[0],  # navy
            "--": palette[1],  # blue
            "-": palette[2],  # teal
            "0": palette[3],  # green
            "+": palette[5],  # orange
            "++": palette[6],  # red
            "+++": palette[7],  # dark red
            "missed": "#7f7f7f",  # gray
            "additional": palette[4],  # gold
            "unaligned": "#c0c0c0",  # light gray
        }

        # Early exit if nothing to draw
        all_notes = self.reference_notes + self.performance_notes
        if not all_notes:
            logger.warning("No notes to visualize")
            return

        # Align times: subtract starting offsets for cleaner display
        perf_time_offset = (
            self.performance_notes[0].start_time if self.performance_notes else 0.0
        )
        ref_time_offset = (
            self.reference_notes[0].start_time if self.reference_notes else 0.0
        )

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
        def _segmentize(
            notes: list[Note], aligned_times: list[tuple[float, float]]
        ) -> tuple[list[float | None], list[float | None]]:
            xs, ys = [], []
            for note, (start, end) in zip(notes, aligned_times, strict=False):
                xs.extend([start, end, None])
                ys.extend([note.pitch, note.pitch, None])
            return xs, ys

        # Reference trace (single color)
        ref_x, ref_y = _segmentize(self.reference_notes, aligned_ref_times)

        # Performance traces grouped by error category for a clearer legend
        category_traces: dict[str, dict[str, list[float | None]]] = defaultdict(
            lambda: {"x": [], "y": []}
        )
        for note, (start, end) in zip(
            self.performance_notes, aligned_perf_times, strict=False
        ):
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
            subplot_titles=(
                "Reference Score",
                "Performance (Colored by Error Category)",
            ),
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

        fig.update_xaxes(
            title_text="Time (seconds)",
            row=2,
            col=1,
            range=[0, max_time * 1.05],
        )
        fig.update_yaxes(
            title_text="MIDI Pitch", range=[min_pitch, max_pitch], row=1, col=1
        )
        fig.update_yaxes(
            title_text="MIDI Pitch", range=[min_pitch, max_pitch], row=2, col=1
        )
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

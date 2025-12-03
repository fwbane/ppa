import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .common import get_logger
from .db_manager import DB_PATH, add_practice_session
from .load_midi import load_midi_notes
from .note import Note
from .performance import Performance
from .session_analysis import scan_performance

logger = get_logger(__name__)


class Session:
    """Represents a practice session with multiple detected performance spans."""

    def __init__(
        self, performance_file_path: str, session_id: Optional[int] = None
    ) -> None:
        """
        Initialize a Session from a performance MIDI file.

        Args:
            performance_file_path: Path to the performance MIDI file
            session_id: Optional database ID if session was loaded from DB
        """
        self.performance_file_path = performance_file_path
        self.session_id = session_id
        self.performance_notes: List[Note] = load_midi_notes(
            performance_file_path
        )
        self.detected_spans: Dict[
            int, List[Tuple[int, int]]
        ] = {}  # ref_id -> list of (start_idx, end_idx)
        self.performances: Dict[
            int, List[Performance]
        ] = {}  # ref_id -> list of Performance objects
        self.reference_library: List[
            Dict
        ] = []  # Store reference library for later use
        self.timestamp: str = datetime.now().isoformat()
        self.duration: float = 0.0

        if self.performance_notes:
            self.duration = (
                self.performance_notes[-1].end_time
                if self.performance_notes
                else 0.0
            )

    def scan_and_identify(
        self,
        reference_library: List[Dict],
        use_dtw_refinement: bool = True,
        dtw_weights: Optional[Dict[str, float]] = None,
        use_progressive_expansion: bool = True,
    ) -> None:
        """
        Scan the performance against all references and identify matching spans.

        Args:
            reference_library: List of reference dictionaries with 'id', 'feature_vector', and 'filename'
            use_dtw_refinement: If True, use DTW-based candidate selection for refinement (requires 'filename' in refs)
            dtw_weights: Optional DTW weights dictionary for refinement
        """
        self.reference_library = reference_library
        logger.info(
            f"Scanning performance against {len(reference_library)} references..."
        )
        self.detected_spans = scan_performance(
            self.performance_notes,
            reference_library,
            use_dtw_refinement=use_dtw_refinement,
            dtw_weights=dtw_weights,
            use_progressive_expansion=use_progressive_expansion,
        )
        logger.info(f"Found matches for {len(self.detected_spans)} references")

    def create_performances(self, reference_library: List[Dict]) -> None:
        """
        Create Performance objects for each detected span.

        Args:
            reference_library: List of reference dictionaries with 'id' and 'filename'
        """
        self.performances = {}

        # Create a lookup dict for reference data
        ref_lookup = {ref["id"]: ref for ref in reference_library}

        for ref_id, spans in self.detected_spans.items():
            if ref_id not in ref_lookup:
                logger.warning(
                    f"Reference ID {ref_id} not found in library, skipping"
                )
                continue

            ref_data = ref_lookup[ref_id]
            ref_filename = ref_data.get("filename")

            if not ref_filename or not os.path.exists(ref_filename):
                logger.warning(
                    f"Reference file not found: {ref_filename}, skipping ref_id {ref_id}"
                )
                continue

            # Load reference notes once per reference
            ref_notes = load_midi_notes(ref_filename)

            performance_list = []
            for start_idx, end_idx in spans:
                # Extract performance notes for this span
                span_perf_notes = self.performance_notes[
                    start_idx : end_idx + 1
                ]

                if not span_perf_notes:
                    logger.warning(
                        f"Empty span at ({start_idx}, {end_idx}), skipping"
                    )
                    continue

                # Create Performance object with Note lists
                performance = Performance(
                    reference_notes=ref_notes,
                    performance_notes=span_perf_notes,
                )
                performance_list.append(performance)

            if performance_list:
                self.performances[ref_id] = performance_list
                logger.info(
                    f"Created {len(performance_list)} Performance objects for ref_id {ref_id}"
                )

    def run_dtw_analysis(
        self, weights: Optional[Dict[str, float]] = None
    ) -> None:
        """
        Run DTW analysis on all Performance objects.

        Args:
            weights: Optional DTW weights dictionary
        """
        logger.info("Running DTW analysis on all performances...")
        total_performances = sum(
            len(perfs) for perfs in self.performances.values()
        )
        count = 0

        for ref_id, performance_list in self.performances.items():
            for performance in performance_list:
                performance.run_dtw_analysis(weights=weights)
                count += 1
                if count % 10 == 0:
                    logger.info(
                        f"Processed {count}/{total_performances} performances..."
                    )

        logger.info(f"Completed DTW analysis on {count} performances")

    def process_all_results(self) -> None:
        """Process DTW results for all Performance objects (already called in run_dtw_analysis, but kept for explicit control)."""
        # Note: process_dtw_results() is already called in run_dtw_analysis()
        # This method is kept for explicit control if needed
        logger.info("Processing DTW results...")
        for ref_id, performance_list in self.performances.items():
            for performance in performance_list:
                if performance.alignment_path is not None:
                    performance.process_dtw_results()

    def save_to_db(self, db_path: str = DB_PATH) -> int:
        """
        Save session and all analysis results to database.

        Args:
            db_path: Path to database file

        Returns:
            Session ID from database
        """
        logger.info("Saving session to database...")

        # Build spans_analysis data structure
        spans_analysis = []

        # Create a lookup dict for reference data
        ref_lookup = (
            {ref["id"]: ref for ref in self.reference_library}
            if self.reference_library
            else {}
        )

        for ref_id, performance_list in self.performances.items():
            # Get reference title from reference library
            ref_data = ref_lookup.get(ref_id, {})
            ref_title = ref_data.get("title", f"Reference {ref_id}")

            for i, performance in enumerate(performance_list):
                # Find the corresponding span
                spans = self.detected_spans.get(ref_id, [])
                if i < len(spans):
                    start_idx, end_idx = spans[i]
                else:
                    logger.warning(
                        f"No span found for performance {i} of ref_id {ref_id}"
                    )
                    continue

                # Serialize performance notes with full analysis data
                performance_notes_serialized = [
                    {
                        "pitch": n.pitch,
                        "start_time": float(n.start_time),
                        "end_time": float(n.end_time),
                        "velocity": n.velocity,
                        "match_type": n.match_type,
                        "error_category": n.error_category
                        if hasattr(n, "error_category")
                        else None,
                        "signed_timing_error": float(n.signed_timing_error)
                        if hasattr(n, "signed_timing_error")
                        else 0.0,
                        "error_cost": float(n.error_cost)
                        if hasattr(n, "error_cost")
                        else 0.0,
                        "ref_note_index": n.ref_note_index
                        if hasattr(n, "ref_note_index")
                        else -1,
                    }
                    for n in performance.performance_notes
                ]

                # Also serialize reference notes for completeness
                reference_notes_serialized = [
                    {
                        "pitch": n.pitch,
                        "start_time": float(n.start_time),
                        "end_time": float(n.end_time),
                        "velocity": n.velocity,
                        "match_type": n.match_type,
                        "error_category": n.error_category
                        if hasattr(n, "error_category")
                        else None,
                        "signed_timing_error": float(n.signed_timing_error)
                        if hasattr(n, "signed_timing_error")
                        else 0.0,
                        "error_cost": float(n.error_cost)
                        if hasattr(n, "error_cost")
                        else 0.0,
                    }
                    for n in performance.reference_notes
                ]

                # Extract analysis results with full note data
                analysis_results = {
                    "dtw_cost": float(performance.alignment_score)
                    if performance.alignment_score
                    else 0.0,
                    "avg_tempo_ratio": 1.0,  # TODO: Calculate from performance data
                    "matched_count": sum(
                        1
                        for n in performance.reference_notes
                        if n.match_type == "matched"
                    ),
                    "missed_count": sum(
                        1
                        for n in performance.reference_notes
                        if n.match_type == "missed"
                    ),
                    "additional_count": sum(
                        1
                        for n in performance.performance_notes
                        if n.match_type == "additional"
                    ),
                    "notes": performance_notes_serialized,  # Full note data for frontend
                    "reference_notes": reference_notes_serialized,  # Reference notes for comparison
                }

                span_data = {
                    "ref_id": ref_id,
                    "ref_title": ref_title,
                    "start_note_index": start_idx,
                    "end_note_index": end_idx,
                    "start_time": float(
                        performance.performance_notes[0].start_time
                    )
                    if performance.performance_notes
                    else 0.0,
                    "end_time": float(
                        performance.performance_notes[-1].end_time
                    )
                    if performance.performance_notes
                    else 0.0,
                    "analysis_results": analysis_results,
                }
                spans_analysis.append(span_data)

        # Save to database
        session_id = add_practice_session(
            timestamp=self.timestamp,
            filename=self.performance_file_path,
            duration=self.duration,
            spans_analysis=spans_analysis,
            db_path=db_path,
        )

        if session_id:
            self.session_id = session_id
            logger.info(f"Session saved with ID: {session_id}")
        else:
            logger.error("Failed to save session to database")

        return session_id

    def to_dict(self) -> Dict[str, Any]:
        """
        Serialize session data for API responses.

        Returns:
            Dictionary representation of the session
        """
        spans_data = []

        for ref_id, performance_list in self.performances.items():
            spans = self.detected_spans.get(ref_id, [])
            for i, performance in enumerate(performance_list):
                if i < len(spans):
                    start_idx, end_idx = spans[i]

                    # Serialize notes for API (simplified - just key fields)
                    ref_notes_serialized = [
                        {
                            "pitch": n.pitch,
                            "start_time": n.start_time,
                            "end_time": n.end_time,
                            "match_type": n.match_type,
                            "error_category": n.error_category,
                            "signed_timing_error": n.signed_timing_error,
                            "error_cost": n.error_cost,
                        }
                        for n in performance.reference_notes
                    ]

                    perf_notes_serialized = [
                        {
                            "pitch": n.pitch,
                            "start_time": n.start_time,
                            "end_time": n.end_time,
                            "match_type": n.match_type,
                            "error_category": n.error_category,
                            "ref_note_index": n.ref_note_index,
                        }
                        for n in performance.performance_notes
                    ]

                    span_data = {
                        "ref_id": ref_id,
                        "start_note_index": start_idx,
                        "end_note_index": end_idx,
                        "start_time": float(
                            performance.performance_notes[0].start_time
                        )
                        if performance.performance_notes
                        else 0.0,
                        "end_time": float(
                            performance.performance_notes[-1].end_time
                        )
                        if performance.performance_notes
                        else 0.0,
                        "alignment_score": float(performance.alignment_score),
                        "reference_notes": ref_notes_serialized,
                        "performance_notes": perf_notes_serialized,
                    }
                    spans_data.append(span_data)

        return {
            "id": self.session_id,
            "timestamp": self.timestamp,
            "filename": self.performance_file_path,
            "duration": self.duration,
            "spans": spans_data,
        }

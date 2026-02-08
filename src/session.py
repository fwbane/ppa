import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .common import get_logger
from .db_manager import DB_PATH, add_practice_session
from .load_midi import load_midi_notes
from .note import Note, serialize_notes
from .performance import Performance
from .session_analysis import scan_performance, refine_match
from .dtw import preprocess_sort_chords, preprocess_sort_chords_with_map, get_refined_threshold
from .library_manager import get_reference_by_id # TODO: Change to DB method? This is confusing

logger = get_logger(__name__)


class Session:
    """Represents a practice session with multiple detected performance spans."""

    def __init__(
        self, performance_file_path: str, session_id: Optional[int] = None, skip_auto_save: bool = False
    ) -> None:
        """
        Initialize a Session from a performance MIDI file.

        Args:
            performance_file_path: Path to the performance MIDI file
            session_id: Optional database ID if session was loaded from DB
            skip_auto_save: If True, skip automatic save to database in constructor
        """
        self.performance_file_path = performance_file_path
        self.session_id = session_id
        self.performance_notes: List[Note] = load_midi_notes(
            performance_file_path
        )
        self.detected_spans: List[Tuple[int, float, int, int, List]] = []  # ref_id, cost, start_idx, end_idx, path
        self.performances: Dict[
            int, List[Performance]
        ] = {}  # ref_id -> list of Performance objects
        self.reference_library: List[
            Dict
        ] = []  # Store reference library for later use
        # Prefer MIDI file modified time for session timestamp; fall back to now if unavailable
        try:
            mtime = os.path.getmtime(performance_file_path)
            self.timestamp: str = datetime.fromtimestamp(mtime).isoformat()
        except Exception:
            self.timestamp: str = datetime.now().isoformat()
        self.duration: float = 0.0
        self.user_score: float = 0.0
        self.linked_audio_path: str = ""
        

        if self.performance_notes:
            self.duration = (
                self.performance_notes[-1].end_time - self.performance_notes[0].start_time
                if self.performance_notes
                else 0.0
            )
            # Use the mapping version to allow translating indices back to original performance notes
            sorted_notes, self.performance_map = preprocess_sort_chords_with_map(self.performance_notes)
            self.feature_vector: List[int] = [n.pitch for n in sorted_notes]
        if self.session_id is None and not skip_auto_save:
            self.session_id = self.save_to_db()

    def scan_and_identify(
        self,
        reference_library: List[Dict],
    ) -> None:
        """
        Scan the performance against all references and identify matching spans.

        Args:
            reference_library: List of reference dictionaries with 'id', 'feature_vector', and 'filename'
        """
        self.reference_library = reference_library

        logger.info(
            f"Scanning performance against {len(reference_library)} references..."
        )

        detected_spans = scan_performance(
            self.feature_vector,
            reference_library,

        )
        refined_matches = []
        for match in detected_spans:
            ref_id = match[0]
            ref = get_reference_by_id(reference_library, ref_id)
            reference_notes = load_midi_notes(ref['filename'])
            refined_threshold = get_refined_threshold(ref['filename'])
            # Translate sorted feature vector indices back to original performance note indices
            orig_start_idx = self.performance_map[match[2]]
            orig_end_idx = self.performance_map[match[3]]
            
            cost, startidx, endidx, path = refine_match(
                reference_notes=reference_notes, # TODO: missed notes being assigned here but not retained/saved
                performance_notes=self.performance_notes,
                start_idx=orig_start_idx,
                end_idx=orig_end_idx,
                threshold_value=refined_threshold
            )
            if cost is not None and startidx != -1 and endidx != -1:
                refined_matches.append((ref_id, cost, startidx, endidx, path))
        logger.info(f"Found matches for {len(self.detected_spans)} references")
        self.detected_spans = refined_matches
    

    def create_performances(self, reference_library: List[Dict]) -> None:
        """
        Create Performance objects for each detected span.

        Args:
            reference_library: List of reference dictionaries with 'id' and 'filename'
        """
        self.performances = {}

        # Create a lookup dict for reference data
        ref_lookup = {ref["id"]: ref for ref in reference_library}
        for span in self.detected_spans:
            ref_id, cost, start_idx, end_idx, path = span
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
                continue # TODO: Delete this code? Does it matter if the filename is there at this point?

            span_perf_notes = self.performance_notes[
                    start_idx : end_idx + 1
            ] # TODO: Use a pointer to the object in the session instead of copying?
            
            # Adjust path to subtract the start_idx from the performance indices
            path = [
                (p[0], p[1] - start_idx if p[1] != -1 else -1)
                for p in path
            ]
            reference_notes = load_midi_notes(ref_filename)
            performance = Performance(
                ref_id=ref_id,
                session_id=self.session_id,
                start_idx=start_idx,
                end_idx=end_idx,
                perf_notes=span_perf_notes,
                reference_notes=reference_notes,
            )
            performance.alignment_score = cost
            performance.alignment_path = path
            if self.performances.get(ref_id):
                self.performances[ref_id].append(performance)
            else:
                self.performances[ref_id] = [performance]
            logger.info(
                f"Added Performance objects for ref_id {ref_id}"
            )


    def process_all_results(self) -> None:
        """Process DTW results for all Performance objects (already called in run_dtw_analysis, but kept for explicit control)."""
        # Note: process_dtw_results() is already called in run_dtw_analysis()
        # This method is kept for explicit control if needed
        logger.info("Processing DTW results...")
        for ref_id, performance_list in self.performances.items():
            for performance in performance_list:
                if performance.alignment_path is not None:
                    performance.process_dtw_results()

    def get_note_range(self, start_idx: int, end_idx: int) -> List[Note]:
        """
        Get a range of notes from the performance notes.
        """
        return self.performance_notes[start_idx:end_idx+1]

    def save_to_db(self, db_path: str = DB_PATH, original_filename: Optional[str] = None) -> int:
        """
        Save session and all analysis results to database.

        Args:
            db_path: Path to database file
            original_filename: Optional original filename to store in database (instead of temp file path)

        Returns:
            Session ID from database
        """
        logger.info("Saving session to database...")

        # Build spans_analysis data structure
        spans_analysis = []

        for ref_id, performance_list in self.performances.items():
            # Get reference title from reference library
            ref_data = get_reference_by_id(self.reference_library, ref_id)
            ref_title = ref_data.get("title", f"Reference {ref_id}") if ref_data else f"Reference {ref_id}"

            # Get all spans for this ref_id, sorted by start_idx to match performance order
            spans_for_ref = [s for s in self.detected_spans if s[0] == ref_id]
            spans_for_ref.sort(key=lambda x: x[2])  # Sort by start_idx

            for i, performance in enumerate(performance_list):
                # Match span to performance by index
                if i < len(spans_for_ref):
                    _, _, start_idx, end_idx, _ = spans_for_ref[i]
                else:
                    logger.warning(
                        f"No span found for performance {i} of ref_id {ref_id}, using performance data"
                    )
                    # Fallback: try to infer from performance notes
                    if not performance.performance_notes:
                        continue
                    # Find the indices in the full performance_notes list
                    first_note = performance.performance_notes[0]
                    last_note = performance.performance_notes[-1]
                    try:
                        start_idx = self.performance_notes.index(first_note)
                        end_idx = self.performance_notes.index(last_note)
                    except ValueError:
                        logger.warning(
                            f"Could not find performance note indices for ref_id {ref_id}, performance {i}"
                        )
                        continue

                # Serialize performance notes with full analysis data
                performance_notes_serialized = serialize_notes(
                    performance.performance_notes
                )

                # Serialize reference notes
                reference_notes_serialized = serialize_notes(
                    performance.reference_notes
                )

                # Extract analysis results with full note data
                analysis_results = {
                    "dtw_cost": float(performance.alignment_score) if performance.alignment_score else 0.0,
                    "avg_tempo_ratio": 1.0,  # TODO: Calculate from performance data
                    "matched_count": sum(
                        1 for n in performance.reference_notes
                        if getattr(n, "match_type", None) == "matched"
                    ),
                    "missed_count": sum(
                        1 for n in performance.reference_notes
                        if getattr(n, "match_type", None) == "missed"
                    ),
                    "additional_count": sum(
                        1 for n in performance.performance_notes
                        if getattr(n, "match_type", None) == "additional"
                    ),
                    "num_right_notes": performance.num_right_notes,
                    "percent_right_notes": performance.percent_right_notes,
                    "num_wrong_notes": performance.num_wrong_notes,
                    "num_extra_notes": performance.num_extra_notes,
                    "num_missed_notes": performance.num_missed_notes,
                    "notes_per_second": performance.notes_per_second,
                    "avg_absolute_duration_error": performance.avg_absolute_duration_error,
                    "avg_absolute_tempo_evenness": performance.avg_absolute_tempo_evenness,
                    "avg_absolute_dynamic_jerkiness": performance.avg_absolute_dynamic_jerkiness,
                    "togetherness_score": performance.togetherness_score,
                    "average_onset_error": performance.average_onset_error,
                    "timing_stats": performance.timing_stats,
                    "dynamics_stats": performance.dynamics_stats,
                    "evenness_stats": performance.evenness_stats,
                    "velocity_stats": performance.velocity_stats,
                    "duration_stats": performance.duration_stats,
                    "notes": performance_notes_serialized,
                    "reference_notes": reference_notes_serialized,
                }

                # Get actual start and end times from the performance notes using indices
                start_time = 0.0
                end_time = 0.0
                if start_idx < len(self.performance_notes) and end_idx < len(self.performance_notes):
                    start_time = float(self.performance_notes[start_idx].start_time)
                    end_time = float(self.performance_notes[end_idx].end_time)
                elif performance.performance_notes:
                    # Fallback to performance notes if indices are out of range
                    start_time = float(performance.performance_notes[0].start_time)
                    end_time = float(performance.performance_notes[-1].end_time)

                span_data = {
                    "span_id": str(uuid.uuid4()),  # Generate unique ID for each span
                    "ref_id": ref_id,
                    "ref_title": ref_title,
                    "start_note_index": start_idx,
                    "end_note_index": end_idx,
                    "start_time": start_time,
                    "end_time": end_time,
                    "analysis_results": analysis_results,
                }
                spans_analysis.append(span_data)

        # Save to database
        # Use original_filename if provided, otherwise use performance_file_path
        filename_to_store = original_filename if original_filename else self.performance_file_path
        session_id = add_practice_session(
            timestamp=self.timestamp,
            filename=filename_to_store,
            duration=self.duration,
            spans_analysis=spans_analysis,
            db_path=db_path,
            user_score=self.user_score,
            audio_filepath=self.linked_audio_path,
            session_id=self.session_id,  # Pass existing session_id to update instead of create
            session_notes=self.performance_notes,  # Store raw session notes for fast retrieval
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
            # Get all spans for this ref_id, sorted by start_idx to match performance order
            spans_for_ref = [s for s in self.detected_spans if s[0] == ref_id]
            spans_for_ref.sort(key=lambda x: x[2])  # Sort by start_idx

            for i, performance in enumerate(performance_list):
                # Match span to performance by index
                if i < len(spans_for_ref):
                    _, _, start_idx, end_idx, _ = spans_for_ref[i]
                else:
                    # Fallback: try to infer from performance notes
                    if not performance.performance_notes:
                        continue
                    try:
                        first_note = performance.performance_notes[0]
                        last_note = performance.performance_notes[-1]
                        start_idx = self.performance_notes.index(first_note)
                        end_idx = self.performance_notes.index(last_note)
                    except ValueError:
                        logger.warning(
                            f"Could not find performance note indices for ref_id {ref_id}, performance {i}"
                        )
                        continue

                # Serialize notes for API
                ref_notes_serialized = serialize_notes(performance.reference_notes)

                perf_notes_serialized = serialize_notes(
                    performance.performance_notes
                )

                span_data = {
                    "span_id": str(uuid.uuid4()),  # Generate unique ID for each span
                    "ref_id": ref_id,
                    "start_note_index": start_idx,
                    "end_note_index": end_idx,
                    "start_time": float(performance.performance_notes[0].start_time)
                    if performance.performance_notes
                    else 0.0,
                    "end_time": float(performance.performance_notes[-1].end_time)
                    if performance.performance_notes
                    else 0.0,
                    "alignment_score": float(performance.alignment_score) if performance.alignment_score else 0.0,
                    "num_right_notes": performance.num_right_notes,
                    "percent_right_notes": performance.percent_right_notes,
                    "num_wrong_notes": performance.num_wrong_notes,
                    "num_extra_notes": performance.num_extra_notes,
                    "num_missed_notes": performance.num_missed_notes,
                    "notes_per_second": performance.notes_per_second,
                    "avg_absolute_duration_error": performance.avg_absolute_duration_error,
                    "avg_absolute_tempo_evenness": performance.avg_absolute_tempo_evenness,
                    "avg_absolute_dynamic_jerkiness": performance.avg_absolute_dynamic_jerkiness,
                    "togetherness_score": performance.togetherness_score,
                    "average_onset_error": performance.average_onset_error,
                    "timing_stats": performance.timing_stats,
                    "dynamics_stats": performance.dynamics_stats,
                    "evenness_stats": performance.evenness_stats,
                    "velocity_stats": performance.velocity_stats,
                    "duration_stats": performance.duration_stats,
                    "reference_notes": ref_notes_serialized,
                    "performance_notes": perf_notes_serialized,
                }
                spans_data.append(span_data)

        return {
            "id": self.session_id,
            "timestamp": self.timestamp,
            "filename": self.performance_file_path,
            "duration": self.duration,
            "user_score": self.user_score,
            "spans": spans_data,
        }

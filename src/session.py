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
from .alignmentResult import AlignmentResult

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
        self.detected_spans: List[AlignmentResult] = []  # List of AlignmentResult objects
        self.performances: Dict[
            int, List[Performance]
        ] = {}  # ref_id -> list of Performance objects
        self.reference_library: List[
            Dict[str, Any]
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
        reference_library: List[Dict[str, Any]],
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
        
        ref_lookup = {int(ref["id"]): ref for ref in reference_library if "id" in ref}
        refined_matches = []
        for match in detected_spans:
            ref = ref_lookup.get(match.ref_id)
            if not ref:
                logger.warning("Reference ID %s missing in lookup during refine", match.ref_id)
                continue
            reference_notes = load_midi_notes(ref['filename'])
            refined_threshold = get_refined_threshold(ref['filename'])
            
            # Translate sorted feature vector indices back to original performance note indices
            orig_start_idx = self.performance_map[match.perf_start]
            orig_end_idx = self.performance_map[match.perf_end]
            
            result = refine_match(
                reference_notes=reference_notes,
                performance_notes=self.performance_notes,
                start_idx=orig_start_idx,
                end_idx=orig_end_idx,
                ref_id=match.ref_id,
                threshold_value=refined_threshold
            )
            
            if result.is_valid:
                refined_matches.append(result)
                
        logger.info(f"Found matches for {len(refined_matches)} references")
        self.detected_spans = refined_matches
    

    def create_performances(self, reference_library: List[Dict[str, Any]]) -> None:
        """
        Create Performance objects for each detected span.

        Args:
            reference_library: List of reference dictionaries with 'id' and 'filename'
        """
        self.performances = {}

        # Create a lookup dict for reference data
        ref_lookup = {ref["id"]: ref for ref in reference_library}
        for result in self.detected_spans:
            ref_id = result.ref_id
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

            span_perf_notes = self.performance_notes[
                    result.perf_start : result.perf_end + 1
            ]
            
            # Adjust path to subtract the start_idx from the performance indices
            path = result.translate_path_to_slice()
            
            reference_notes = load_midi_notes(ref_filename)
            performance = Performance(
                ref_id=ref_id,
                session_id=self.session_id,
                perf_notes=span_perf_notes,
                reference_notes=reference_notes,
                alignment_result=result
            )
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
            ref_data = next((ref for ref in self.reference_library if ref.get("id") == ref_id), None)
            ref_title = ref_data.get("title", f"Reference {ref_id}") if ref_data else f"Reference {ref_id}"

            # Get all spans for this ref_id, sorted by start_idx to match performance order
            spans_for_ref = [s for s in self.detected_spans if s.ref_id == ref_id]
            spans_for_ref.sort(key=lambda x: x.perf_start)  # Sort by start_idx

            for i, performance in enumerate(performance_list):
                # Match span to performance by index
                if i < len(spans_for_ref):
                    result = spans_for_ref[i]
                    start_idx = result.perf_start
                    end_idx = result.perf_end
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

                # Update AlignmentResult with serialized notes for storage compatibility
                # (Though we might want to move this serialization to db_manager later)
                result.detailed_stats["notes"] = performance_notes_serialized
                result.detailed_stats["reference_notes"] = reference_notes_serialized
                
                if not result.span_id:
                    result.span_id = str(uuid.uuid4())

                spans_analysis.append(result)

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
            spans_for_ref = [s for s in self.detected_spans if s.ref_id == ref_id]
            spans_for_ref.sort(key=lambda x: x.perf_start)  # Sort by start_idx

            for i, performance in enumerate(performance_list):
                # Match span to performance by index
                if i < len(spans_for_ref):
                    result = spans_for_ref[i]
                    start_idx = result.perf_start
                    end_idx = result.perf_end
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

                if not result.span_id:
                    result.span_id = str(uuid.uuid4())

                span_data = {
                    "span_id": result.span_id,
                    "ref_id": ref_id,
                    "start_note_index": start_idx,
                    "end_note_index": end_idx,
                    "start_time": result.start_time,
                    "end_time": result.end_time,
                    "alignment_score": result.cost,
                    "matched_count": result.matched_count,
                    "missed_count": result.missed_count,
                    "additional_count": result.additional_count,
                    "num_right_notes": result.num_right_notes,
                    "percent_right_notes": result.percent_right_notes,
                    "num_wrong_notes": result.num_wrong_notes,
                    "num_extra_notes": result.num_extra_notes,
                    "num_missed_notes": result.num_missed_notes,
                    "notes_per_second": result.notes_per_second,
                    "avg_absolute_duration_error": result.avg_absolute_duration_error,
                    "avg_absolute_tempo_evenness": result.avg_absolute_tempo_evenness,
                    "avg_absolute_dynamic_jerkiness": result.avg_absolute_dynamic_jerkiness,
                    "togetherness_score": result.togetherness_score,
                    "average_onset_error": result.average_onset_error,
                    "timing_stats": result.detailed_stats.get("timing_stats", {}),
                    "dynamics_stats": result.detailed_stats.get("dynamics_stats", {}),
                    "evenness_stats": result.detailed_stats.get("evenness_stats", {}),
                    "velocity_stats": result.detailed_stats.get("velocity_stats", {}),
                    "duration_stats": result.detailed_stats.get("duration_stats", {}),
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

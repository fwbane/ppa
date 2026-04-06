from dataclasses import dataclass
from typing import Any

from .common import get_logger

logger = get_logger(__name__)


def _build_note_serialization_payload(note: "Note") -> dict[str, Any]:
    """Return a dict with every attribute that should be shared across the API and storage."""
    duration = note.duration
    return {
        "pitch": int(note.pitch),
        "start_time": float(note.start_time),
        "end_time": float(note.end_time),
        "duration": float(duration),
        "velocity": int(note.velocity),
        "cluster_id": int(note.cluster_id),
        "match_type": note.match_type,
        "error_category": note.error_category,
        "signed_timing_error": float(note.signed_timing_error),
        "pitch_mismatch_error": int(note.pitch_mismatch_error),
        "duration_error": float(note.duration_error),
        "dynamic_jerkiness": float(note.dynamic_jerkiness),
        "tempo_evenness": float(note.tempo_evenness),
        "timing_error_category": note.timing_error_category,
        "pitch_error_category": note.pitch_error_category,
        "duration_error_category": note.duration_error_category,
        "dynamic_jerkiness_category": note.dynamic_jerkiness_category,
        "tempo_evenness_category": note.tempo_evenness_category,
        "error_cost": float(note.error_cost),
        "ref_note_index": int(note.ref_note_index),
        "mapped_start_time": float(note.mapped_start_time),
        "previous_time_offset": float(note.previous_time_offset),
        "next_time_offset": float(note.next_time_offset),
    }


@dataclass
class Note:
    """Represents a single MIDI note event."""

    pitch: int
    start_time: float
    end_time: float
    velocity: int
    previous_time_offset: float = 0.0
    next_time_offset: float = 0.0
    duration: float = 0.0
    cluster_id: int = -1

    # --- Analysis Attributes (Populated by Performance.process_dtw_results) ---

    # Visualization State
    match_type: str = "unaligned"  # 'matched', 'missed', 'additional'
    error_category: str = "0"  # e.g., 'very_early', 'late_3', 'missed'

    # Calculated Errors
    signed_timing_error: float = 0.0  # Seconds. Positive=Late, Negative=Early
    pitch_mismatch_error: int = 0  # Semitones
    duration_error: float = 0.0
    tempo_evenness: float = 0.0
    dynamic_jerkiness: float = 0.0
    timing_error_category: str = "0"
    pitch_error_category: str = "0"
    duration_error_category: str = "0"
    dynamic_jerkiness_category: str = "0"
    tempo_evenness_category: str = "0"

    error_cost: float = 0.0  # Aggregated cost for coloring/scoring

    # Linkage
    ref_note_index: int = -1  # Index of the aligned note in the reference list

    # Positioning for Extra Notes
    mapped_start_time: float = 0.0

    def to_dict(self) -> dict:
        """Serialize this note using the shared schema for API and storage."""
        return _build_note_serialization_payload(self)


def serialize_note(note: "Note") -> dict[str, Any]:
    """Return the complete serialized representation for a Note."""
    return _build_note_serialization_payload(note)


def serialize_notes(notes: list["Note"]) -> list[dict[str, Any]]:
    """Serialize a list of Note objects using ``serialize_note``."""
    return [serialize_note(note) for note in notes]


def _coerce_notes(notes: list) -> list[Note]:
    """Ensure a list of dictionaries is converted into Note instances."""
    if not notes:
        return []
    converted: list[Note] = []
    for n in notes:
        if isinstance(n, Note):
            converted.append(n)
        elif isinstance(n, dict):
            converted.append(_dict_to_note(n))
    return converted


def _normalized_time_fields(note: dict | Note) -> tuple[float, float]:
    """Extract start/end times with sensible fallbacks from Note or dict."""
    if isinstance(note, Note):
        return float(note.start_time), float(note.end_time)

    start_time = note.get("start_time", note.get("time_start", 0.0))
    end_time = note.get("end_time", note.get("time_end"))
    duration = note.get("duration")
    if end_time is None and duration is not None:
        end_time = float(start_time) + float(duration)
    if end_time is None:
        end_time = start_time
    return float(start_time), float(end_time)


def _dict_to_note(note_dict: dict) -> Note:
    """Convert a stored note dictionary into a Note instance with defaults."""
    start_time, end_time = _normalized_time_fields(note_dict)
    return Note(
        pitch=int(note_dict.get("pitch", 0)),
        start_time=start_time,
        end_time=end_time,
        velocity=int(note_dict.get("velocity", 0) or 0),
        previous_time_offset=float(note_dict.get("previous_time_offset", 0.0) or 0.0),
        next_time_offset=float(note_dict.get("next_time_offset", 0.0) or 0.0),
        duration=float(note_dict.get("duration", end_time - start_time)),
        cluster_id=int(note_dict.get("cluster_id", -1) or -1),
        match_type=str(note_dict.get("match_type", "unaligned")),
        error_category=str(note_dict.get("error_category", "0")),
        signed_timing_error=float(note_dict.get("signed_timing_error", 0.0) or 0.0),
        pitch_mismatch_error=int(note_dict.get("pitch_mismatch_error", 0) or 0),
        duration_error=float(note_dict.get("duration_error", 0.0) or 0.0),
        tempo_evenness=float(note_dict.get("tempo_evenness", 0.0) or 0.0),
        dynamic_jerkiness=float(note_dict.get("dynamic_jerkiness", 0.0) or 0.0),
        timing_error_category=str(note_dict.get("timing_error_category", "0")),
        pitch_error_category=str(note_dict.get("pitch_error_category", "0")),
        duration_error_category=str(note_dict.get("duration_error_category", "0")),
        dynamic_jerkiness_category=str(
            note_dict.get("dynamic_jerkiness_category", "0")
        ),
        tempo_evenness_category=str(note_dict.get("tempo_evenness_category", "0")),
        error_cost=float(note_dict.get("error_cost", 0.0) or 0.0),
        ref_note_index=int(note_dict.get("ref_note_index", -1) or -1),
        mapped_start_time=float(
            note_dict.get("mapped_start_time", start_time) or start_time
        ),
    )

from dataclasses import dataclass
from typing import Any, Dict, List

from .common import get_logger

logger = get_logger(__name__)


def _build_note_serialization_payload(note: "Note") -> Dict[str, Any]:
    """Return a dict with every attribute that should be shared across the API and storage."""
    duration = note.duration
    return {
        "pitch": int(note.pitch),
        "start_time": float(note.start_time),
        "end_time": float(note.end_time),
        "duration": float(duration),
        "velocity": int(note.velocity),
        "match_type": note.match_type,
        "error_category": note.error_category,
        "signed_timing_error": float(note.signed_timing_error),
        "pitch_mismatch_error": int(note.pitch_mismatch_error),
        "duration_error": float(note.duration_error),
        "dynamic_jerkiness": float(note.dynamic_jerkiness),
        "timing_error_category": note.timing_error_category,
        "pitch_error_category": note.pitch_error_category,
        "duration_error_category": note.duration_error_category,
        "dynamic_jerkiness_category": note.dynamic_jerkiness_category,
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

    # --- Analysis Attributes (Populated by Performance.process_dtw_results) ---

    # Visualization State
    match_type: str = "unaligned"  # 'matched', 'missed', 'additional'
    error_category: str = "0"  # e.g., 'very_early', 'late_3', 'missed'

    # Calculated Errors
    signed_timing_error: float = 0.0  # Seconds. Positive=Late, Negative=Early
    pitch_mismatch_error: int = 0  # Semitones
    duration_error: float = 0.0
    dynamic_jerkiness: float = 0.0
    timing_error_category: str = "0"
    pitch_error_category: str = "0"
    duration_error_category: str = "0"
    dynamic_jerkiness_category: str = "0"

    error_cost: float = 0.0  # Aggregated cost for coloring/scoring

    # Linkage
    ref_note_index: int = -1  # Index of the aligned note in the reference list

    # Positioning for Extra Notes
    mapped_start_time: float = 0.0

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time

    def to_dict(self) -> dict:
        """Serialize this note using the shared schema for API and storage."""
        return _build_note_serialization_payload(self)


def serialize_note(note: "Note") -> Dict[str, Any]:
    """Return the complete serialized representation for a Note."""
    return _build_note_serialization_payload(note)


def serialize_notes(notes: List["Note"]) -> List[Dict[str, Any]]:
    """Serialize a list of Note objects using ``serialize_note``."""
    return [serialize_note(note) for note in notes]
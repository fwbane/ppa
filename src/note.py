from dataclasses import dataclass
from common import get_logger

logger = get_logger(__name__)


@dataclass
class Note:
    """Represents a single MIDI note event."""
    pitch: int
    start_time: float
    end_time: float
    velocity: int
    
    # --- Analysis Attributes (Populated by Performance.process_dtw_results) ---
    
    # Visualization State
    match_type: str = 'unaligned'     # 'matched', 'missed', 'additional'
    error_category: str = 'neutral'   # e.g., 'very_early', 'late_3', 'missed'
    
    # Calculated Errors
    signed_timing_error: float = 0.0  # Seconds. Positive=Late, Negative=Early
    pitch_mismatch_error: int = 0     # Semitones
    error_cost: float = 0.0           # Aggregated cost for coloring/scoring
    
    # Linkage
    ref_note_index: int = -1          # Index of the aligned note in the reference list
    
    # Positioning for Extra Notes
    mapped_start_time: float = None   # Where this note "fits" in the reference timeline

    @property
    def duration(self):
        return self.end_time - self.start_time
from dataclasses import dataclass

@dataclass
class Note:
    """Represents a single MIDI note event."""
    pitch: int
    start_time: float
    end_time: float
    velocity: int
    
    # New Fields for Visualization
    signed_timing_error: float = 0.0  # Raw error (seconds): Positive=Late, Negative=Early
    pitch_mismatch_error: int = 0     # Raw error (semitones)
    error_category: str = 'neutral'   # e.g., 'very_early', 'late_3', 'missed', 'additional'
    match_type: str = 'unaligned'     # e.g., 'matched', 'missed', 'additional'    
    # --- Attributes for Analysis/Visualization ---
    # These will be populated AFTER DTW alignment
    ref_note_index: int = -1 # Index of the aligned reference note (for path tracing)
    error_cost: float = 0.0  # The total error cost accumulated for this note (for color-coding)
    match_type: str = 'unaligned' # e.g., 'match', 'missed', 'additional'

    @property
    def duration(self):
        return self.end_time - self.start_time

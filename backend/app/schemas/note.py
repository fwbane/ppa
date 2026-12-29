"""Schemas for note and segmentation payloads."""

from pydantic import BaseModel, Field, model_validator


class NoteEvent(BaseModel):
    """Normalized note event for piano-roll payloads."""

    note_id: str
    pitch: int = Field(ge=0, le=127)
    onset: float = Field(ge=0)
    duration: float = Field(gt=0)
    velocity: int = Field(ge=0, le=127)


class AlignedNote(NoteEvent):
    """Aligned note with analytical metadata used by visualization modes."""

    ref_note_index: int | None = None
    # Further attack of the ornament on this reference note (ref_note_index is
    # then None): neither matched one-to-one nor an extra note.
    ornament_ref_note_index: int | None = None
    expected_start_time: float | None = None
    # cluster_id is only unique within the segment/reference it was assigned
    # from (see build_reference_clusters) -- callers that pool AlignedNotes
    # across segments must key on (segment_id, cluster_id), not cluster_id
    # alone, or unrelated chords from different segments get merged.
    segment_id: str | None = None
    cluster_id: int | None = None
    signed_timing_error: float | None = None
    pitch_mismatch_error: float | None = None
    duration_error: float | None = None
    dynamic_jerkiness: float | None = None
    # Signed companion of dynamic_jerkiness (= its size / 127), in MIDI velocity:
    # positive = louder than the surrounding notes of the same line.
    velocity_deviation: float | None = None
    tempo_evenness: float | None = None
    # Signed companion of tempo_evenness (= 1 - its size): how much shorter the
    # step into this note was than the player's own local tempo calls for.
    # Positive = hurried, negative = dragged. See app.services.tempo_curve.
    tempo_ratio_delta: float | None = None
    # Onset minus its chord's mean onset; None for lone notes and rolled chords.
    chord_offset: float | None = None
    error_cost: float | None = None


class MetricStatBundle(BaseModel):
    """Distribution summary for one error metric across a set of notes."""

    mean: float = 0.0
    median: float = 0.0
    stdev: float = 0.0
    min: float = 0.0
    max: float = 0.0


class AggregateStats(BaseModel):
    """Rolled-up performance metrics, computed once at segment-write time and persisted."""

    note_count: float = 0.0
    accuracy_percent: float = 0.0
    notes_per_second: float = 0.0
    alignment_cost: float = 0.0
    average_error_cost: float = 0.0
    avg_timing_error_ms: float = 0.0
    avg_togetherness: float | None = None  # None = nothing written together
    avg_dynamic_jerkiness: float = 0.0
    avg_tempo_evenness: float = 0.0

    # Match-classification counts. Computed when the caller supplies the full
    # reference note list for this specific performance (see
    # PerformanceAnalyzer.aggregate_performance_stats); pooled aggregates sum
    # them from the per-segment stats when those are passed, else leave 0.
    matched_count: int = 0
    wrong_pitch_count: int = 0
    missed_count: int = 0
    extra_count: int = 0
    ornament_note_count: int = 0
    percent_right_notes: float = 0.0

    # Coverage/accuracy split (see compute_match_counts). The "attempted span"
    # is the reference notes between the first and last matched reference
    # onset; unmatched reference notes inside it are "missed", outside it
    # "unplayed". accuracy_percent above is about notes only: right notes over
    # attempted plus extra notes;
    # execution_score_percent is the matched-notes-only score
    # (100 * (1 - mean error_cost)).
    reference_note_count: int = 0
    attempted_reference_note_count: int = 0
    unplayed_count: int = 0
    coverage_percent: float = 0.0
    execution_score_percent: float = 0.0

    # From the tempo curve fitted to the take (app.services.tempo_curve): stops
    # and deliberate tempo change, both kept out of the timing error.
    pause_count: int = 0
    tempo_variation_percent: float = 0.0

    # Moments where both hands play: the typical distance between them, and
    # which one tends to come later (positive = right). None = not measured.
    hand_gap_ms: float | None = None
    hand_lag_ms: float | None = None

    timing_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    pitch_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    duration_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    jerkiness_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    tempo_evenness_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    velocity_deviation_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    velocity_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    cluster_offset_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)


class SegmentBoundary(BaseModel):
    """Detected or user-created reference segment in a practice timeline."""

    segment_id: str | None = None
    reference_id: str
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)
    confidence_score: float = Field(ge=0, le=1)
    # Computed once when the segment's performance notes are (re)persisted --
    # see Segment.aggregate_stats and practices.py's
    # _recompute_and_persist_performance_notes. None only for segments
    # created before this field existed and never since re-saved.
    aggregate_stats: AggregateStats | None = None

    @model_validator(mode="after")
    def validate_range(self) -> "SegmentBoundary":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be greater than start_time")
        return self


class SegmentNotesWindowResponse(BaseModel):
    """Time-window subset of aligned notes for infinite scroll/pan behavior."""

    segment_id: str
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)
    items: list[AlignedNote]

    @model_validator(mode="after")
    def validate_range(self) -> "SegmentNotesWindowResponse":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be greater than start_time")
        return self

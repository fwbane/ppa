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
    tempo_evenness: float | None = None
    # Signed companion to tempo_evenness (which stays unsigned -- it feeds
    # compute_error_cost's 0-1 assumption directly). Direction-only signal
    # for coloring; see compute_tempo_ratio_delta.
    tempo_ratio_delta: float | None = None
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
    avg_togetherness: float = 0.0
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
    # "unplayed". accuracy_percent above charges missed and extra notes;
    # execution_score_percent is the matched-notes-only score
    # (100 * (1 - mean error_cost)).
    reference_note_count: int = 0
    attempted_reference_note_count: int = 0
    unplayed_count: int = 0
    coverage_percent: float = 0.0
    execution_score_percent: float = 0.0

    timing_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    pitch_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    duration_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    jerkiness_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    tempo_evenness_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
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

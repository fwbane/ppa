"""Schemas for practice-facing API payloads."""

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.schemas.note import AlignedNote, NoteEvent, SegmentBoundary


class PracticeUploadAcceptedResponse(BaseModel):
    """Accepted upload response for asynchronous MIDI processing."""

    practice_id: str
    status: str = "processing"


class PracticeSummary(BaseModel):
    """Row model for practice library listing."""

    practice_id: str
    performed_at: datetime
    filename: str
    duration_ms: float = Field(ge=0)
    note_count: int = Field(ge=0)
    detected_references_count: int = Field(ge=0)
    accuracy_percent: float | None = None
    notes_per_second: float | None = None
    alignment_cost: float | None = None
    avg_timing_error_ms: float | None = None
    avg_togetherness: float | None = None


class PracticeListResponse(BaseModel):
    """Paginated response contract for the practice library."""

    items: list[PracticeSummary]
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)


class PracticeDetailResponse(BaseModel):
    """Detailed practice payload including timeline and raw notes."""

    practice_id: str
    performed_at: datetime
    filename: str
    duration_ms: float = Field(ge=0)
    audio_url: str | None = None
    notes: list[NoteEvent]
    segments: list[SegmentBoundary]


class AddSegmentRequest(BaseModel):
    """Manual segment request from highlighted piano-roll range."""

    reference_id: str
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)

    @model_validator(mode="after")
    def validate_range(self) -> "AddSegmentRequest":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be greater than start_time")
        return self


class AddSegmentResponse(BaseModel):
    """Updated segment list after manual segment creation."""

    practice_id: str
    segments: list[SegmentBoundary]


class MetricStatBundle(BaseModel):
    """Distribution summary for one error metric across a set of notes."""

    mean: float = 0.0
    median: float = 0.0
    stdev: float = 0.0
    min: float = 0.0
    max: float = 0.0


class AggregateStats(BaseModel):
    """Rolled-up performance metrics, computed server-side so the frontend stays thin."""

    note_count: float = 0.0
    accuracy_percent: float = 0.0
    notes_per_second: float = 0.0
    alignment_cost: float = 0.0
    average_error_cost: float = 0.0
    avg_timing_error_ms: float = 0.0
    avg_togetherness: float = 0.0
    avg_dynamic_jerkiness: float = 0.0
    avg_tempo_evenness: float = 0.0

    # Match-classification counts. Only populated when the caller supplies the
    # full reference note list for this specific performance (see
    # PerformanceAnalyzer.aggregate_performance_stats); pooled/historical
    # aggregates across many practices leave these at 0.
    matched_count: int = 0
    wrong_pitch_count: int = 0
    missed_count: int = 0
    extra_count: int = 0
    percent_right_notes: float = 0.0

    timing_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    pitch_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    duration_error_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    jerkiness_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)
    tempo_evenness_stats: MetricStatBundle = Field(default_factory=MetricStatBundle)


class PerformanceDetailResponse(BaseModel):
    """Payload for the dual-roll performance analytical view."""

    practice_id: str
    reference_id: str
    performance_notes: list[AlignedNote]
    reference_notes: list[AlignedNote]
    aggregate_stats: AggregateStats = Field(default_factory=AggregateStats)

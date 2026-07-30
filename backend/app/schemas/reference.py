"""Schemas for reference-library API payloads."""

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.schemas.note import AlignedNote


class UpdateReferenceRequest(BaseModel):
    """Partial metadata update for a reference piece."""

    title: str | None = None
    composer: str | None = None

    @model_validator(mode="after")
    def validate_not_empty(self) -> "UpdateReferenceRequest":
        if self.title is None and self.composer is None:
            raise ValueError("At least one of title or composer must be provided.")
        return self


class UpdateReferenceResponse(BaseModel):
    """Confirmation payload after a reference metadata update."""

    reference_id: str
    title: str
    composer: str


class ReferenceSummary(BaseModel):
    """Row model for reference library listing."""

    reference_id: str
    title: str
    composer: str
    times_performed: int = Field(ge=0)
    accuracy_percent: float | None = None
    latest_accuracy_percent: float | None = None
    notes_per_second: float | None = None
    alignment_cost: float | None = None
    avg_timing_error_ms: float | None = None
    avg_togetherness: float | None = None
    filename: str | None = None


class ReferenceListResponse(BaseModel):
    """Paginated response contract for reference list endpoints."""

    items: list[ReferenceSummary]
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)


class HistoricalNoteAverage(BaseModel):
    """Aggregated note-level historical errors for trouble spots."""

    ref_note_index: int = Field(ge=0)
    mean_error: float | None = None
    stddev_error: float | None = None
    avg_timing_error: float | None = None
    avg_togetherness: float | None = None
    avg_jerkiness: float | None = None
    avg_tempo_evenness: float | None = None
    avg_accuracy: float | None = None
    avg_pitch_mismatch: float | None = None
    avg_velocity: float | None = None
    avg_duration_error: float | None = None


class TrendTimelinePoint(BaseModel):
    """Historical timeline point for analytical trend charting."""

    timestamp: datetime
    value: float


class ReferencePerformanceHistoryItem(BaseModel):
    """A historical performance entry for one take (segment) of this reference."""

    practice_id: str
    segment_id: str
    performed_at: datetime
    note_count: int = 0
    accuracy_percent: float | None = None
    average_error_cost: float | None = None
    notes_per_second: float | None = None
    alignment_cost: float | None = None
    avg_timing_error_ms: float | None = None
    avg_togetherness: float | None = None
    avg_dynamic_jerkiness: float | None = None


class ReferenceDetailResponse(BaseModel):
    """Detailed reference payload with note, trend, and history data."""

    reference_id: str
    title: str
    composer: str
    notes: list[AlignedNote]
    historical_note_averages: list[HistoricalNoteAverage]
    trend_timeline: list[TrendTimelinePoint]
    performance_history: list[ReferencePerformanceHistoryItem]


class ReferenceUploadFileResult(BaseModel):
    """Per-file outcome for reference upload operations."""

    filename: str
    status: str
    reference_id: str | None = None
    note_count: int = 0
    coarse_seed_size: int = 0
    error: str | None = None


class ReferenceUploadResponse(BaseModel):
    """Single-file reference upload response payload."""

    result: ReferenceUploadFileResult


class ReferenceBatchUploadResponse(BaseModel):
    """Batch reference upload response with partial success details."""

    total_files: int = Field(ge=0)
    ingested_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    results: list[ReferenceUploadFileResult]

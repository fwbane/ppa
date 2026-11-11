"""Schemas for practice-facing API payloads."""

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.schemas.note import AggregateStats, AlignedNote, MetricStatBundle, NoteEvent, SegmentBoundary


class PracticeUploadAcceptedResponse(BaseModel):
    """Accepted upload response for asynchronous MIDI processing."""

    practice_id: str
    status: str = "processing"


class PracticeStatusResponse(BaseModel):
    """Minimal analysis status, cheap enough to poll while a practice processes."""

    id: str
    status: str
    error_message: str | None = None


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
    # 'processing' | 'ready' | 'failed'
    status: str = "ready"
    error_message: str | None = None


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
    # The stored file path (PracticeSession.audio_url) is a server filesystem
    # path and is deliberately not exposed; playback is synthesized in the
    # browser from `notes`.
    # True when the stored MIDI file no longer exists on disk. (A file that
    # exists but holds zero notes is not "missing".)
    source_file_missing: bool = False
    # 'processing' | 'ready' | 'failed'; segments are empty until 'ready'.
    status: str = "ready"
    error_message: str | None = None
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


class PerformanceDetailResponse(BaseModel):
    """Payload for the dual-roll performance analytical view."""

    practice_id: str
    practice_filename: str
    reference_id: str
    reference_title: str
    performance_notes: list[AlignedNote]
    reference_notes: list[AlignedNote]
    aggregate_stats: AggregateStats = Field(default_factory=AggregateStats)

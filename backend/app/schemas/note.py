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
    expected_start_time: float | None = None
    cluster_id: int | None = None
    signed_timing_error: float | None = None
    pitch_mismatch_error: float | None = None
    duration_error: float | None = None
    dynamic_jerkiness: float | None = None
    tempo_evenness: float | None = None
    error_cost: float | None = None


class SegmentBoundary(BaseModel):
    """Detected or user-created reference segment in a practice timeline."""

    segment_id: str | None = None
    reference_id: str
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)
    confidence_score: float = Field(ge=0, le=1)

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

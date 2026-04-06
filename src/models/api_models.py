"""Pydantic models for API boundaries."""

from typing import Any

from pydantic import BaseModel, Field


class DirectoryScanRequest(BaseModel):
    """Request payload for scanning a reference directory."""

    directory_path: str


class AddSpanRequest(BaseModel):
    """Request payload for creating a session span."""

    ref_id: int
    start_time: float
    end_time: float


class SpanPayload(BaseModel):
    """Typed representation of span updates from frontend."""

    span_id: str | None = None
    ref_id: int
    ref_title: str | None = None
    start_note_index: int | None = None
    end_note_index: int | None = None
    start_time: float
    end_time: float
    analysis_results: dict[str, Any] | None = None


class UpdateReferenceRequest(BaseModel):
    """Request payload for updating reference metadata."""

    title: str | None = None
    composer: str | None = None
    performer: str | None = None


class SessionUploadResponse(BaseModel):
    """Response payload for uploaded session analysis."""

    id: int
    session_id: int
    filename: str
    duration: float
    spans_count: int
    message: str


class ReferenceCreateResponse(BaseModel):
    """Response payload for a created reference."""

    id: int
    title: str
    composer: str | None = None
    performer: str | None = None
    filename: str
    message: str = Field(default="Reference added successfully")

"""Session and span endpoints."""

from typing import Any

from fastapi import APIRouter, File, Query, UploadFile

from ..load_midi import load_midi_notes
from ..models import AddSpanRequest, SessionUploadResponse, SpanPayload
from ..services.path_service import resolve_session_file_path
from .dependencies import session_service, span_service

router = APIRouter(tags=["sessions"])


@router.get("/api/sessions")
async def get_sessions() -> list[dict[str, Any]]:
    return session_service.list_sessions()


@router.get("/api/v1/sessions/{session_id}")
async def get_session(session_id: int) -> dict[str, Any]:
    return session_service.get_session(session_id)


@router.get("/api/v1/sessions/{session_id}/notes")
async def get_session_notes_endpoint(
    session_id: int,
    start_time: float | None = Query(default=None),
    end_time: float | None = Query(default=None),
    padding: float = Query(default=0.5),
) -> list[dict[str, Any]]:
    notes = session_service.session_repo.notes(
        session_id=session_id,
        start_time=start_time,
        end_time=end_time,
        padding=padding,
    )
    if notes:
        return notes
    session_data = session_service.get_session(session_id)
    session_file_path = resolve_session_file_path(session_data["filename"])
    midi_notes = load_midi_notes(session_file_path)
    if start_time is not None and end_time is not None:
        s = start_time - padding
        e = end_time + padding
        midi_notes = [
            n
            for n in midi_notes
            if (n.start_time >= s and n.start_time <= e)
            or (n.end_time >= s and n.end_time <= e)
            or (n.start_time <= s and n.end_time >= e)
        ]
    return [
        {
            "pitch": int(n.pitch),
            "start_time": float(n.start_time),
            "end_time": float(n.end_time),
            "velocity": int(n.velocity),
        }
        for n in midi_notes
    ]


@router.post("/api/v1/sessions/{session_id}/spans/add")
async def add_session_span_endpoint(
    session_id: int, request: AddSpanRequest
) -> dict[str, Any]:
    return span_service.add_span(
        session_id=session_id,
        ref_id=request.ref_id,
        start_time=request.start_time,
        end_time=request.end_time,
    )


@router.put("/api/v1/sessions/{session_id}/spans")
async def update_session_spans_endpoint(
    session_id: int, spans: list[SpanPayload]
) -> dict[str, Any]:
    return span_service.update_spans(
        session_id=session_id,
        spans=[span.model_dump() for span in spans],
    )


@router.post("/api/v1/sessions", response_model=SessionUploadResponse)
async def upload_and_analyze_session(
    file: UploadFile = File(...),
) -> SessionUploadResponse:
    payload = session_service.upload_and_analyze(file)
    return SessionUploadResponse(**payload)

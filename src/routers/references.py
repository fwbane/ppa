"""Reference management endpoints."""

from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status

from ..models import (
    DirectoryScanRequest,
    ReferenceCreateResponse,
    UpdateReferenceRequest,
)
from .dependencies import reference_service

router = APIRouter(tags=["references"])


@router.get("/api/v1/references")
async def get_references(
    include_stats: bool = Query(default=False),
) -> list[dict[str, Any]]:
    return reference_service.list_references(include_stats=include_stats)


@router.get("/api/v1/references/{reference_id}")
async def get_reference(reference_id: int) -> dict[str, Any]:
    return reference_service.get_reference(reference_id)


@router.get("/api/v1/references/{reference_id}/history")
async def get_reference_history(reference_id: int) -> list[dict[str, Any]]:
    return reference_service.reference_history(reference_id)


@router.post("/api/v1/references", response_model=ReferenceCreateResponse)
async def add_reference(
    file: UploadFile = File(...),
    title: str | None = None,
    composer: str | None = None,
    performer: str | None = None,
) -> ReferenceCreateResponse:
    return ReferenceCreateResponse(
        **reference_service.add_reference(
            file=file,
            title=title,
            composer=composer,
            performer=performer,
        )
    )


@router.get("/api/v1/references/{reference_id}/stats")
async def get_reference_stats_endpoint(reference_id: int) -> dict[str, Any]:
    ref = reference_service.reference_repo.get(reference_id)
    if not ref:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reference {reference_id} not found",
        )
    stats = reference_service.reference_repo.stats(reference_id)
    if stats:
        return stats
    return {
        "reference_id": reference_id,
        "total_practice_sessions": 0,
        "total_spans": 0,
        "total_notes_played": 0,
        "avg_timing_error": 0.0,
        "avg_duration_error": 0.0,
        "avg_dtw_cost": 0.0,
        "problematic_notes": [],
        "message": "No practice data found for this reference",
    }


@router.get("/api/v1/references/{reference_id}/notes/{ref_note_index}/stats")
async def get_note_stats_endpoint(
    reference_id: int, ref_note_index: int
) -> dict[str, Any]:
    ref = reference_service.reference_repo.get(reference_id)
    if not ref:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reference {reference_id} not found",
        )
    stats = reference_service.reference_repo.note_stats(reference_id, ref_note_index)
    if stats:
        return stats
    return {
        "reference_id": reference_id,
        "ref_note_index": ref_note_index,
        "times_played": 0,
        "avg_timing_error": 0.0,
        "min_timing_error": 0.0,
        "max_timing_error": 0.0,
        "std_timing_error": 0.0,
        "avg_duration_error": 0.0,
        "avg_pitch_mismatch": 0.0,
        "avg_error_cost": 0.0,
        "match_type_counts": {},
        "message": "No practice data found for this note",
    }


@router.post("/api/v1/references/scan-directory")
async def scan_directory_endpoint(
    request: DirectoryScanRequest,
) -> dict[str, Any]:
    return reference_service.scan_directory(request.directory_path)


@router.put("/api/v1/references/{reference_id}")
async def update_reference_endpoint(
    reference_id: int, request: UpdateReferenceRequest
) -> dict[str, Any]:
    return reference_service.update_reference(
        reference_id=reference_id,
        title=request.title,
        composer=request.composer,
        performer=request.performer,
    )

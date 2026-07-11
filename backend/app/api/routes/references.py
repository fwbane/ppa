"""Reference ingestion plus reference-library analytics endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.core.errors import NotFoundError, ProcessingError, ValidationDomainError
from app.db.models import PerformanceNote, PracticeSession, ReferenceNote, ReferencePiece, Segment
from app.repositories.reference_repository import ReferenceRepository
from app.schemas.note import AlignedNote, NoteEvent
from app.schemas.reference import (
    HistoricalNoteAverage,
    ReferenceDetailResponse,
    ReferenceListResponse,
    ReferencePerformanceHistoryItem,
    ReferenceSummary,
    ReferenceBatchUploadResponse,
    ReferenceUploadFileResult,
    ReferenceUploadResponse,
    TrendTimelinePoint,
    UpdateReferenceRequest,
    UpdateReferenceResponse,
)
from app.services.performance_analyzer import PerformanceAnalyzer
from app.services.reference_ingestion_service import ReferenceIngestionService

router = APIRouter(prefix="/references", tags=["references"])
_performance_analyzer = PerformanceAnalyzer()
logger = logging.getLogger(__name__)


@router.get("", response_model=ReferenceListResponse)
def list_references(
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ReferenceListResponse:
    repository = ReferenceRepository(db)
    references, total = repository.get_paginated_references(limit=limit, offset=offset)

    items: list[ReferenceSummary] = []
    for reference in references:
        performance_rows = _performance_rows_for_reference(db, reference.id)
        aligned_notes = [_performance_row_to_aligned(row) for row in performance_rows]
        aggregate = _performance_analyzer.aggregate_performance_stats(aligned_notes)
        has_history = bool(performance_rows)
        times_performed = int(
            db.scalar(
                select(func.count(func.distinct(Segment.practice_id))).where(Segment.reference_id == reference.id)
            )
            or 0
        )
        items.append(
            ReferenceSummary(
                reference_id=reference.id,
                title=reference.title,
                composer=reference.composer,
                times_performed=times_performed,
                accuracy_percent=aggregate.accuracy_percent if has_history else None,
                notes_per_second=aggregate.notes_per_second if has_history else None,
                alignment_cost=aggregate.alignment_cost if has_history else None,
                avg_timing_error_ms=aggregate.avg_timing_error_ms if has_history else None,
                avg_togetherness=aggregate.avg_togetherness if has_history else None,
                filename=reference.filename,
            )
        )

    return ReferenceListResponse(items=items, limit=limit, offset=offset, total=total)


@router.get("/{reference_id}", response_model=ReferenceDetailResponse)
def get_reference_detail(
    reference_id: str,
    trend_mode: str = Query(default="error_cost"),
    db: Session = Depends(get_db),
) -> ReferenceDetailResponse:
    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        raise NotFoundError(
            code="reference_not_found",
            message=f"Reference '{reference_id}' not found.",
        )

    repository = ReferenceRepository(db)
    try:
        trend_timeline = repository.get_trend_timeline_data(reference_id, mode=trend_mode)
    except ValueError as exc:
        raise ValidationDomainError(code="invalid_trend_mode", message=str(exc)) from exc

    historical_rows = repository.get_historical_note_averages(reference_id)
    practice_history = db.execute(
        select(PracticeSession.id, PracticeSession.performed_at)
        .join(Segment, Segment.practice_id == PracticeSession.id)
        .where(Segment.reference_id == reference_id)
        .group_by(PracticeSession.id, PracticeSession.performed_at)
        .order_by(PracticeSession.performed_at.desc(), PracticeSession.id.desc())
    ).all()

    performance_history: list[ReferencePerformanceHistoryItem] = []
    for practice_id, performed_at in practice_history:
        performance_rows = _performance_rows_for_practice_reference(db, practice_id, reference_id)
        aligned_notes = [_performance_row_to_aligned(row) for row in performance_rows]
        aggregate = _performance_analyzer.aggregate_performance_stats(aligned_notes)
        has_notes = bool(performance_rows)
        performance_history.append(
            ReferencePerformanceHistoryItem(
                practice_id=practice_id,
                performed_at=performed_at,
                accuracy_percent=aggregate.accuracy_percent if has_notes else None,
                average_error_cost=aggregate.average_error_cost if has_notes else None,
                notes_per_second=aggregate.notes_per_second if has_notes else None,
                alignment_cost=aggregate.alignment_cost if has_notes else None,
                avg_timing_error_ms=aggregate.avg_timing_error_ms if has_notes else None,
                avg_togetherness=aggregate.avg_togetherness if has_notes else None,
            )
        )

    return ReferenceDetailResponse(
        reference_id=reference.id,
        title=reference.title,
        composer=reference.composer,
        notes=[_reference_note_to_note_event(note) for note in sorted(reference.notes, key=lambda note: note.note_index)],
        historical_note_averages=[HistoricalNoteAverage(**row) for row in historical_rows],
        trend_timeline=[TrendTimelinePoint(timestamp=timestamp, value=value) for timestamp, value in trend_timeline],
        performance_history=performance_history,
    )


@router.put("/{reference_id}", response_model=UpdateReferenceResponse)
def update_reference(
    reference_id: str,
    payload: UpdateReferenceRequest,
    db: Session = Depends(get_db),
) -> UpdateReferenceResponse:
    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        raise NotFoundError(
            code="reference_not_found",
            message=f"Reference '{reference_id}' not found.",
        )

    if payload.title is not None:
        reference.title = payload.title
    if payload.composer is not None:
        reference.composer = payload.composer
    db.commit()
    logger.info("reference_metadata_updated reference_id=%s", reference_id)

    return UpdateReferenceResponse(reference_id=reference.id, title=reference.title, composer=reference.composer)


@router.post("/upload", response_model=ReferenceUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_reference(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> ReferenceUploadResponse:
    service = ReferenceIngestionService(db)
    content = await file.read()
    logger.info("reference_upload_started filename=%s size_bytes=%s", file.filename or "reference.mid", len(content))
    result = service.ingest_reference_file(file.filename or "reference.mid", content)

    if result.status == "failed":
        raise ProcessingError(
            code="invalid_reference_file",
            message=result.error or "Invalid reference file.",
            status_code=422,
        )

    logger.info(
        "reference_upload_completed reference_id=%s note_count=%s status=%s",
        result.reference_id,
        result.note_count,
        result.status,
    )
    return ReferenceUploadResponse(result=ReferenceUploadFileResult(**result.__dict__))


@router.post("/upload-batch", response_model=ReferenceBatchUploadResponse)
async def upload_reference_batch(
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> ReferenceBatchUploadResponse:
    service = ReferenceIngestionService(db)
    results: list[ReferenceUploadFileResult] = []
    logger.info("reference_batch_upload_started total_files=%s", len(files))

    for upload in files:
        content = await upload.read()
        outcome = service.ingest_reference_file(upload.filename or "reference.mid", content)
        results.append(ReferenceUploadFileResult(**outcome.__dict__))

    response = ReferenceBatchUploadResponse(
        total_files=len(results),
        ingested_count=sum(1 for result in results if result.status == "ingested"),
        duplicate_count=sum(1 for result in results if result.status == "duplicate"),
        failed_count=sum(1 for result in results if result.status == "failed"),
        results=results,
    )
    logger.info(
        "reference_batch_upload_completed ingested=%s duplicates=%s failed=%s",
        response.ingested_count,
        response.duplicate_count,
        response.failed_count,
    )
    return response


def _performance_rows_for_reference(db: Session, reference_id: str) -> list[PerformanceNote]:
    return db.scalars(
        select(PerformanceNote)
        .join(Segment, Segment.id == PerformanceNote.segment_id)
        .where(Segment.reference_id == reference_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()


def _performance_rows_for_practice_reference(
    db: Session,
    practice_id: str,
    reference_id: str,
) -> list[PerformanceNote]:
    return db.scalars(
        select(PerformanceNote)
        .join(Segment, Segment.id == PerformanceNote.segment_id)
        .where(Segment.practice_id == practice_id, Segment.reference_id == reference_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()


def _performance_row_to_aligned(row: PerformanceNote) -> AlignedNote:
    return AlignedNote(
        note_id=row.id,
        pitch=row.pitch,
        onset=row.onset,
        duration=row.duration,
        velocity=row.velocity,
        ref_note_index=row.mapped_ref_note_index,
        expected_start_time=row.expected_start_time,
        cluster_id=row.cluster_id,
        signed_timing_error=row.signed_timing_error,
        pitch_mismatch_error=row.pitch_mismatch_error,
        duration_error=row.duration_error,
        dynamic_jerkiness=row.dynamic_jerkiness,
        tempo_evenness=row.tempo_evenness,
        error_cost=row.error_cost,
    )


def _reference_note_to_note_event(note: ReferenceNote) -> NoteEvent:
    return NoteEvent(
        note_id=note.id,
        pitch=note.pitch,
        onset=note.onset,
        duration=note.duration,
        velocity=note.velocity,
    )

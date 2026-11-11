"""Reference ingestion plus reference-library analytics endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.core.errors import NotFoundError, ProcessingError, ValidationDomainError
from app.db.models import PracticeSession, ReferenceNote, ReferencePiece, Segment
from app.repositories.reference_repository import ReferenceRepository
from app.schemas.note import AggregateStats, AlignedNote, NoteEvent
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
from app.services.reference_ingestion_service import ReferenceIngestionService

router = APIRouter(prefix="/references", tags=["references"])
logger = logging.getLogger(__name__)


@router.get("", response_model=ReferenceListResponse)
def list_references(
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ReferenceListResponse:
    repository = ReferenceRepository(db)
    references, total = repository.get_paginated_references(limit=limit, offset=offset)

    # Two grouped queries for the whole page instead of two per reference.
    reference_ids = [reference.id for reference in references]
    times_performed_by_ref: dict[str, int] = {}
    latest_stats_by_ref: dict[str, dict | None] = {}
    if reference_ids:
        times_performed_by_ref = {
            reference_id: int(count)
            for reference_id, count in db.execute(
                select(Segment.reference_id, func.count(func.distinct(Segment.practice_id)))
                .where(Segment.reference_id.in_(reference_ids))
                .group_by(Segment.reference_id)
            )
        }
        # Most recent take per reference (newest practice, then latest start).
        ranked = (
            select(
                Segment.reference_id.label("reference_id"),
                Segment.aggregate_stats.label("aggregate_stats"),
                func.row_number()
                .over(
                    partition_by=Segment.reference_id,
                    order_by=(PracticeSession.performed_at.desc(), Segment.start_time.desc()),
                )
                .label("rank"),
            )
            .join(PracticeSession, PracticeSession.id == Segment.practice_id)
            .where(Segment.reference_id.in_(reference_ids))
            .subquery()
        )
        latest_stats_by_ref = {
            reference_id: stats
            for reference_id, stats in db.execute(select(ranked.c.reference_id, ranked.c.aggregate_stats).where(ranked.c.rank == 1))
        }

    items: list[ReferenceSummary] = []
    for reference in references:
        # aggregate_stats is computed once whenever a segment referencing
        # this piece changes (see practices.py's
        # _recompute_reference_aggregate_stats) -- not recomputed from raw
        # notes on every list request.
        aggregate = AggregateStats(**reference.aggregate_stats) if reference.aggregate_stats else None
        times_performed = times_performed_by_ref.get(reference.id, 0)
        # Most recent take's own accuracy, distinct from `aggregate` above
        # (which pools every historical take into one running average).
        latest_segment_stats = latest_stats_by_ref.get(reference.id)
        latest_accuracy_percent = (
            AggregateStats(**latest_segment_stats).accuracy_percent if latest_segment_stats else None
        )
        items.append(
            ReferenceSummary(
                reference_id=reference.id,
                title=reference.title,
                composer=reference.composer,
                times_performed=times_performed,
                accuracy_percent=aggregate.accuracy_percent if aggregate else None,
                latest_accuracy_percent=latest_accuracy_percent,
                notes_per_second=aggregate.notes_per_second if aggregate else None,
                alignment_cost=aggregate.alignment_cost if aggregate else None,
                avg_timing_error_ms=aggregate.avg_timing_error_ms if aggregate else None,
                avg_togetherness=aggregate.avg_togetherness if aggregate else None,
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

    # Precomputed on segment write/delete (see practices.py's
    # _recompute_reference_note_averages) and read as-is here.
    historical_rows = reference.note_averages or []
    # One row per take (Segment), not pooled per practice -- each segment's
    # aggregate_stats is already precomputed (see practices.py's
    # _recompute_and_persist_performance_notes), so this is a plain read.
    segment_history = db.execute(
        select(Segment, PracticeSession.performed_at)
        .join(PracticeSession, PracticeSession.id == Segment.practice_id)
        .where(Segment.reference_id == reference_id)
        .order_by(PracticeSession.performed_at.desc(), Segment.start_time.desc())
    ).all()

    performance_history: list[ReferencePerformanceHistoryItem] = []
    for segment, performed_at in segment_history:
        stats = AggregateStats(**segment.aggregate_stats) if segment.aggregate_stats else None
        performance_history.append(
            ReferencePerformanceHistoryItem(
                practice_id=segment.practice_id,
                segment_id=segment.id,
                performed_at=performed_at,
                note_count=int(stats.note_count) if stats else 0,
                accuracy_percent=stats.accuracy_percent if stats else None,
                average_error_cost=stats.average_error_cost if stats else None,
                notes_per_second=stats.notes_per_second if stats else None,
                alignment_cost=stats.alignment_cost if stats else None,
                avg_timing_error_ms=stats.avg_timing_error_ms if stats else None,
                avg_togetherness=stats.avg_togetherness if stats else None,
                avg_dynamic_jerkiness=stats.avg_dynamic_jerkiness if stats else None,
            )
        )

    return ReferenceDetailResponse(
        reference_id=reference.id,
        title=reference.title,
        composer=reference.composer,
        notes=_reference_notes_to_aligned_notes(reference.notes),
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
def upload_reference(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> ReferenceUploadResponse:
    service = ReferenceIngestionService(db)
    content = file.file.read()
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
def upload_reference_batch(
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> ReferenceBatchUploadResponse:
    service = ReferenceIngestionService(db)
    results: list[ReferenceUploadFileResult] = []
    logger.info("reference_batch_upload_started total_files=%s", len(files))

    for upload in files:
        content = upload.file.read()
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


def _reference_note_to_note_event(note: ReferenceNote) -> NoteEvent:
    return NoteEvent(
        note_id=note.id,
        pitch=note.pitch,
        onset=note.onset,
        duration=note.duration,
        velocity=note.velocity,
    )


def _reference_notes_to_aligned_notes(notes: list[ReferenceNote]) -> list[AlignedNote]:
    """Notes sorted by note_index, with cluster_id read off the persisted column.

    cluster_id is computed once at ingestion time (see
    ReferenceIngestionService.ingest_reference_file) and backfilled via
    scripts/backfill_reference_note_cluster_ids.py whenever
    build_reference_clusters' chord-detection window changes -- not
    recomputed per request.
    """
    ordered = sorted(notes, key=lambda note: note.note_index)
    return [
        AlignedNote(
            note_id=note.id,
            pitch=note.pitch,
            onset=note.onset,
            duration=note.duration,
            velocity=note.velocity,
            cluster_id=note.cluster_id,
        )
        for note in ordered
    ]

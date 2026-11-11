"""Practice ingestion and analytical retrieval endpoints."""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable
from pathlib import Path
from time import perf_counter

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_background_session_factory, get_db
from app.core.config import get_settings
from app.core.errors import NotFoundError, ProcessingError
from app.db.models import PerformanceNote, PracticeSession, ReferenceNote, ReferencePiece, Segment
from app.repositories.practice_repository import PracticeRepository
from app.schemas.note import AggregateStats, AlignedNote, NoteEvent, SegmentBoundary, SegmentNotesWindowResponse
from app.schemas.practice import (
    AddSegmentRequest,
    AddSegmentResponse,
    PerformanceDetailResponse,
    PracticeDetailResponse,
    PracticeListResponse,
    PracticeStatusResponse,
    PracticeSummary,
    PracticeUploadAcceptedResponse,
)
from app.services.midi_processor import MidiProcessingError, MidiProcessor
from app.services.practice_ingestion_service import (
    analyze_practice,
    infer_performed_at,
    performance_analyzer,
    performance_row_to_aligned,
    persist_segment_with_metrics,
    read_practice_notes,
    recompute_and_persist_performance_notes,
    recompute_practice_aggregate_stats,
    recompute_reference_aggregate_stats,
    recompute_reference_note_averages,
    segment_stats_for,
    to_reference_events,
)
from app.services.storage import StorageService

router = APIRouter(prefix="/practices", tags=["practices"])
logger = logging.getLogger(__name__)

_storage_service = StorageService(str(Path(get_settings().upload_dir).resolve()))


def _is_inside_storage_root(path: str) -> bool:
    """True only for files we own (under the upload dir); never delete user originals."""
    try:
        Path(path).resolve().relative_to(_storage_service.root_dir.resolve())
    except (ValueError, OSError):
        return False
    return True


@router.post("/upload", response_model=PracticeUploadAcceptedResponse, status_code=status.HTTP_202_ACCEPTED)
def upload_practice(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    # The browser's File.lastModified for the selected file (ms since epoch),
    # if the client sends it -- reflects the original file's OS modified time,
    # which is usually the actual practice date, unlike server upload time.
    client_modified_at: float | None = Form(default=None),
    db: Session = Depends(get_db),
    session_factory: Callable[[], Session] = Depends(get_background_session_factory),
) -> PracticeUploadAcceptedResponse:
    """Validate and store the upload, then analyze it in a background task.

    A plain ``def`` so FastAPI runs it in a worker thread. The MIDI is parsed
    here so a corrupt file is rejected immediately; segmentation runs after
    the 202 is sent and moves the practice from 'processing' to 'ready' or
    'failed'.
    """
    content = file.file.read()
    logger.info("practice_upload_started filename=%s size_bytes=%s", file.filename or "practice.mid", len(content))
    if not content:
        raise ProcessingError(code="empty_upload", message="Practice upload is empty.", status_code=400)

    file_sha256 = hashlib.sha256(content).hexdigest()
    existing = db.execute(
        select(PracticeSession.id, PracticeSession.status).where(PracticeSession.file_sha256 == file_sha256)
    ).first()
    if existing is not None:
        message = f"This file has already been uploaded as practice '{existing.id}'."
        if existing.status == "failed":
            message = (
                f"This file has already been uploaded as practice '{existing.id}', whose analysis failed. "
                "Delete that practice before uploading the file again."
            )
        raise ProcessingError(code="duplicate_practice", message=message, status_code=409)

    stored_upload = _storage_service.save_practice_upload(file.filename or "practice.mid", content)
    try:
        try:
            notes, metadata = MidiProcessor(stored_upload.absolute_path).extract_notes_with_metadata()
        except MidiProcessingError as exc:
            raise ProcessingError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc

        practice = PracticeSession(
            filename=stored_upload.original_filename,
            duration_ms=metadata.total_duration_ms,
            audio_url=stored_upload.absolute_path,
            file_sha256=file_sha256,
            performed_at=infer_performed_at(stored_upload.original_filename, client_modified_at),
            status="processing",
        )
        db.add(practice)
        db.commit()
    except BaseException:
        # Nothing references the saved file yet; don't leave it orphaned.
        db.rollback()
        Path(stored_upload.absolute_path).unlink(missing_ok=True)
        raise

    background_tasks.add_task(_analyze_practice_in_background, practice.id, notes, session_factory)
    logger.info("practice_upload_accepted practice_id=%s notes=%s", practice.id, len(notes))
    return PracticeUploadAcceptedResponse(practice_id=practice.id, status="processing")


def _analyze_practice_in_background(
    practice_id: str,
    notes: list[NoteEvent],
    session_factory: Callable[[], Session],
) -> None:
    """Run segmentation for an uploaded practice; never leave it 'processing'.

    Runs after the response is sent (BackgroundTasks), in its own session.
    ``analyze_practice`` is looked up in this module so tests can patch it here.
    """
    started = perf_counter()
    db = session_factory()
    try:
        try:
            practice = db.get(PracticeSession, practice_id)
            if practice is None:
                logger.warning("practice_analysis_skipped practice_id=%s reason=deleted", practice_id)
                return
            segment_count = analyze_practice(db, practice=practice, notes=notes)
            practice.status = "ready"
            practice.error_message = None
            db.commit()
        except Exception as exc:
            logger.exception("practice_analysis_failed practice_id=%s", practice_id)
            db.rollback()
            _mark_practice_failed(db, practice_id, f"{type(exc).__name__}: {exc}")
            return
        logger.info(
            "practice_upload_completed practice_id=%s segments=%s notes=%s duration_ms=%.0f",
            practice_id,
            segment_count,
            len(notes),
            (perf_counter() - started) * 1000.0,
        )
    finally:
        db.close()


def _mark_practice_failed(db: Session, practice_id: str, message: str) -> None:
    try:
        practice = db.get(PracticeSession, practice_id)
        if practice is None:
            return
        practice.status = "failed"
        practice.error_message = message[:1024]
        db.commit()
    except Exception:
        # Startup's fail_interrupted_practices is the last line of defence.
        logger.exception("practice_mark_failed_failed practice_id=%s", practice_id)
        db.rollback()


def _require_practice_notes(practice: PracticeSession) -> list:
    """Return the practice's notes or raise 409 if the source file is unusable."""
    notes = read_practice_notes(practice)
    if not notes:
        raise ProcessingError(
            code="practice_file_missing",
            message=(
                f"The source MIDI file for practice '{practice.id}' is missing or empty, "
                "so this segment cannot be re-analyzed."
            ),
            status_code=409,
        )
    return notes


@router.get("", response_model=PracticeListResponse)
def list_practices(
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PracticeListResponse:
    repository = PracticeRepository(db)
    practices, total = repository.get_paginated_practices(limit=limit, offset=offset)

    # One grouped query for the whole page instead of one count per practice.
    detected_counts: dict[str, int] = {}
    if practices:
        detected_counts = {
            practice_id: int(count)
            for practice_id, count in db.execute(
                select(Segment.practice_id, func.count(func.distinct(Segment.reference_id)))
                .where(Segment.practice_id.in_([practice.id for practice in practices]))
                .group_by(Segment.practice_id)
            )
        }

    items: list[PracticeSummary] = []
    for practice in practices:
        detected_references_count = detected_counts.get(practice.id, 0)
        # aggregate_stats is computed once whenever this practice's segments
        # change (see recompute_practice_aggregate_stats) -- not recomputed
        # from raw notes on every list request.
        aggregate = AggregateStats(**practice.aggregate_stats) if practice.aggregate_stats else None
        items.append(
            PracticeSummary(
                practice_id=practice.id,
                performed_at=practice.performed_at,
                filename=practice.filename,
                duration_ms=practice.duration_ms,
                note_count=int(aggregate.note_count) if aggregate else 0,
                detected_references_count=detected_references_count,
                accuracy_percent=aggregate.accuracy_percent if aggregate else None,
                notes_per_second=aggregate.notes_per_second if aggregate else None,
                alignment_cost=aggregate.alignment_cost if aggregate else None,
                avg_timing_error_ms=aggregate.avg_timing_error_ms if aggregate else None,
                avg_togetherness=aggregate.avg_togetherness if aggregate else None,
                status=practice.status,
                error_message=practice.error_message,
            )
        )

    return PracticeListResponse(items=items, limit=limit, offset=offset, total=total)


@router.get("/{practice_id}/status", response_model=PracticeStatusResponse)
def get_practice_status(practice_id: str, db: Session = Depends(get_db)) -> PracticeStatusResponse:
    # Column-only select: no ORM entity, no MIDI file, no notes.
    row = db.execute(
        select(PracticeSession.id, PracticeSession.status, PracticeSession.error_message).where(
            PracticeSession.id == practice_id
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )
    return PracticeStatusResponse(id=row.id, status=row.status, error_message=row.error_message)


@router.get("/{practice_id}", response_model=PracticeDetailResponse)
def get_practice_detail(practice_id: str, db: Session = Depends(get_db)) -> PracticeDetailResponse:
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    notes = read_practice_notes(practice)
    segments = db.scalars(
        select(Segment).where(Segment.practice_id == practice_id).order_by(Segment.start_time.asc(), Segment.id.asc())
    ).all()
    return PracticeDetailResponse(
        practice_id=practice.id,
        performed_at=practice.performed_at,
        filename=practice.filename,
        duration_ms=practice.duration_ms,
        source_file_missing=not (practice.audio_url and Path(practice.audio_url).exists()),
        status=practice.status,
        error_message=practice.error_message,
        notes=notes,
        segments=[_segment_to_schema(segment) for segment in segments],
    )


@router.delete("/{practice_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_practice(practice_id: str, db: Session = Depends(get_db)) -> None:
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    affected_reference_ids = set(
        db.scalars(select(Segment.reference_id).where(Segment.practice_id == practice_id).distinct()).all()
    )
    audio_path = practice.audio_url

    db.delete(practice)
    for reference_id in affected_reference_ids:
        recompute_reference_aggregate_stats(db=db, reference_id=reference_id)
        recompute_reference_note_averages(db=db, reference_id=reference_id)
    db.commit()

    if audio_path and _is_inside_storage_root(audio_path):
        try:
            os.remove(audio_path)
        except OSError:
            pass

    logger.info("practice_delete_completed practice_id=%s", practice_id)


@router.post("/{practice_id}/segments", response_model=AddSegmentResponse)
def add_manual_segment(
    practice_id: str,
    payload: AddSegmentRequest,
    db: Session = Depends(get_db),
) -> AddSegmentResponse:
    logger.info(
        "manual_segment_add_started practice_id=%s reference_id=%s range=(%s,%s)",
        practice_id,
        payload.reference_id,
        payload.start_time,
        payload.end_time,
    )
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    reference = db.get(ReferencePiece, payload.reference_id)
    if reference is None:
        raise NotFoundError(
            code="reference_not_found",
            message=f"Reference '{payload.reference_id}' not found.",
        )

    notes = _require_practice_notes(practice)
    boundary = SegmentBoundary(
        reference_id=payload.reference_id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        confidence_score=1.0,
    )
    persist_segment_with_metrics(
        db=db,
        practice=practice,
        practice_notes=notes,
        boundary=boundary,
        reference_notes=to_reference_events(reference.notes),
        reference_title=reference.title,
        reference_timing_metadata=reference.timing_metadata,
        reference_pattern_family=reference.pattern_family,
    )
    recompute_practice_aggregate_stats(db=db, practice=practice)
    recompute_reference_aggregate_stats(db=db, reference_id=payload.reference_id)
    recompute_reference_note_averages(db=db, reference_id=payload.reference_id)
    db.commit()
    logger.info("manual_segment_add_completed practice_id=%s reference_id=%s", practice_id, payload.reference_id)

    segments = db.scalars(
        select(Segment).where(Segment.practice_id == practice_id).order_by(Segment.start_time.asc(), Segment.id.asc())
    ).all()
    return AddSegmentResponse(practice_id=practice_id, segments=[_segment_to_schema(segment) for segment in segments])


@router.put("/{practice_id}/segments/{segment_id}", response_model=AddSegmentResponse)
def update_segment(
    practice_id: str,
    segment_id: str,
    payload: AddSegmentRequest,
    db: Session = Depends(get_db),
) -> AddSegmentResponse:
    """Update one segment's reference/time range and re-run alignment for it.

    Only touches the one segment addressed by ``segment_id`` -- callers
    should send one request per segment that actually changed, not the
    whole segment list.
    """
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    segment = db.get(Segment, segment_id)
    if segment is None or segment.practice_id != practice_id:
        raise NotFoundError(
            code="segment_not_found",
            message=f"Segment '{segment_id}' not found for practice.",
        )

    reference = db.get(ReferencePiece, payload.reference_id)
    if reference is None:
        raise NotFoundError(
            code="reference_not_found",
            message=f"Reference '{payload.reference_id}' not found.",
        )

    logger.info(
        "segment_update_started practice_id=%s segment_id=%s reference_id=%s range=(%s,%s)",
        practice_id,
        segment_id,
        payload.reference_id,
        payload.start_time,
        payload.end_time,
    )

    # Read the notes before touching anything: if the source file is gone the
    # segment (and its stored notes) must be left exactly as they are.
    notes = _require_practice_notes(practice)

    old_reference_id = segment.reference_id
    segment.reference_id = payload.reference_id
    segment.start_time = payload.start_time
    segment.end_time = payload.end_time
    segment.confidence_score = 1.0
    db.query(PerformanceNote).filter(PerformanceNote.segment_id == segment.id).delete()
    db.flush()

    boundary = SegmentBoundary(
        reference_id=payload.reference_id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        confidence_score=1.0,
    )
    recompute_and_persist_performance_notes(
        db=db,
        segment=segment,
        practice_notes=notes,
        boundary=boundary,
        reference_notes=to_reference_events(reference.notes),
        reference_title=reference.title,
        reference_timing_metadata=reference.timing_metadata,
        reference_pattern_family=reference.pattern_family,
    )
    recompute_practice_aggregate_stats(db=db, practice=practice)
    recompute_reference_aggregate_stats(db=db, reference_id=payload.reference_id)
    recompute_reference_note_averages(db=db, reference_id=payload.reference_id)
    if old_reference_id != payload.reference_id:
        recompute_reference_aggregate_stats(db=db, reference_id=old_reference_id)
        recompute_reference_note_averages(db=db, reference_id=old_reference_id)
    db.commit()
    logger.info("segment_update_completed practice_id=%s segment_id=%s", practice_id, segment_id)

    segments = db.scalars(
        select(Segment).where(Segment.practice_id == practice_id).order_by(Segment.start_time.asc(), Segment.id.asc())
    ).all()
    return AddSegmentResponse(practice_id=practice_id, segments=[_segment_to_schema(segment) for segment in segments])


@router.delete("/{practice_id}/segments/{segment_id}", response_model=AddSegmentResponse)
def delete_segment(
    practice_id: str,
    segment_id: str,
    db: Session = Depends(get_db),
) -> AddSegmentResponse:
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    segment = db.get(Segment, segment_id)
    if segment is None or segment.practice_id != practice_id:
        raise NotFoundError(
            code="segment_not_found",
            message=f"Segment '{segment_id}' not found for practice.",
        )

    reference_id = segment.reference_id
    db.delete(segment)
    recompute_practice_aggregate_stats(db=db, practice=practice)
    recompute_reference_aggregate_stats(db=db, reference_id=reference_id)
    recompute_reference_note_averages(db=db, reference_id=reference_id)
    db.commit()
    logger.info("segment_delete_completed practice_id=%s segment_id=%s", practice_id, segment_id)

    segments = db.scalars(
        select(Segment).where(Segment.practice_id == practice_id).order_by(Segment.start_time.asc(), Segment.id.asc())
    ).all()
    return AddSegmentResponse(practice_id=practice_id, segments=[_segment_to_schema(segment) for segment in segments])


@router.get("/{practice_id}/performances/{reference_id}", response_model=PerformanceDetailResponse)
def get_performance_detail(
    practice_id: str,
    reference_id: str,
    db: Session = Depends(get_db),
) -> PerformanceDetailResponse:
    """Combined view across every segment of this reference within the practice.

    For a single take, prefer the segment-scoped
    ``GET .../segments/{segment_id}/performance`` endpoint below -- this one
    pools notes from all matching segments together (e.g. if the same piece
    was played twice in one practice, both takes get averaged per note).
    """
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        raise NotFoundError(
            code="reference_not_found",
            message=f"Reference '{reference_id}' not found.",
        )

    segments = db.scalars(
        select(Segment)
        .where(Segment.practice_id == practice_id, Segment.reference_id == reference_id)
        .order_by(Segment.start_time.asc())
    ).all()
    segment_ids = [segment.id for segment in segments]
    performance_rows = (
        db.scalars(
            select(PerformanceNote)
            .where(PerformanceNote.segment_id.in_(segment_ids))
            .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
        ).all()
        if segment_ids
        else []
    )
    return _build_performance_detail_response(
        practice_id=practice_id,
        reference_id=reference_id,
        reference=reference,
        practice=practice,
        performance_notes=[performance_row_to_aligned(row) for row in performance_rows],
        # Match-classification counts (matched/wrong/missed/extra) don't have a
        # clean meaning once multiple takes are pooled together -- e.g. a note
        # matched in one take and missed in another would double-count against
        # a single reference note total. Only the single-take, segment-scoped
        # endpoint below reports them.
        include_match_counts=len(segment_ids) <= 1,
        # Several takes: accuracy/coverage/counts are rolled up from each
        # take's persisted stats instead.
        segment_stats=segment_stats_for(segments) if len(segment_ids) > 1 else None,
    )


@router.get("/{practice_id}/segments/{segment_id}/performance", response_model=PerformanceDetailResponse)
def get_segment_performance_detail(
    practice_id: str,
    segment_id: str,
    db: Session = Depends(get_db),
) -> PerformanceDetailResponse:
    """Single-take performance view, scoped to exactly one detected/added segment."""
    segment = db.get(Segment, segment_id)
    if segment is None or segment.practice_id != practice_id:
        raise NotFoundError(
            code="segment_not_found",
            message=f"Segment '{segment_id}' not found for practice.",
        )

    reference = db.get(ReferencePiece, segment.reference_id)
    if reference is None:
        raise NotFoundError(
            code="reference_not_found",
            message=f"Reference '{segment.reference_id}' not found.",
        )

    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    performance_rows = db.scalars(
        select(PerformanceNote)
        .where(PerformanceNote.segment_id == segment_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()
    return _build_performance_detail_response(
        practice_id=practice_id,
        reference_id=segment.reference_id,
        reference=reference,
        practice=practice,
        performance_notes=[performance_row_to_aligned(row) for row in performance_rows],
        # Already computed once and persisted when the segment's notes were
        # last (re)aligned -- reuse it instead of rolling the stats up again.
        precomputed_stats=AggregateStats(**segment.aggregate_stats) if segment.aggregate_stats else None,
    )


def _build_performance_detail_response(
    *,
    practice_id: str,
    reference_id: str,
    reference: ReferencePiece,
    practice: PracticeSession,
    performance_notes: list[AlignedNote],
    include_match_counts: bool = True,
    precomputed_stats: AggregateStats | None = None,
    segment_stats: list[AggregateStats] | None = None,
) -> PerformanceDetailResponse:
    """Shared response builder for both the reference-pooled and segment-scoped views.

    When ``performance_notes`` comes from a single segment, at most one note
    ever maps to a given ``ref_note_index`` (the aligner dedupes within a
    segment), so the averaging below is a no-op. When pooled across several
    segments (the reference-level endpoint), it blends duplicate mappings.
    """
    reference_notes = [_reference_note_to_aligned(note) for note in sorted(reference.notes, key=lambda n: n.note_index)]
    by_ref_index: dict[int, list[AlignedNote]] = {}
    for note in performance_notes:
        if note.ref_note_index is None:
            continue
        by_ref_index.setdefault(note.ref_note_index, []).append(note)

    for note in reference_notes:
        if note.ref_note_index is None or note.ref_note_index not in by_ref_index:
            continue
        aligned_group = by_ref_index[note.ref_note_index]
        note.error_cost = round(sum(item.error_cost or 0.0 for item in aligned_group) / len(aligned_group), 6)
        note.signed_timing_error = round(
            sum(item.signed_timing_error or 0.0 for item in aligned_group) / len(aligned_group),
            6,
        )
        note.pitch_mismatch_error = round(
            sum(item.pitch_mismatch_error or 0.0 for item in aligned_group) / len(aligned_group),
            6,
        )
        note.duration_error = round(sum(item.duration_error or 0.0 for item in aligned_group) / len(aligned_group), 6)
        # None = not measured (no same-register neighbour); average only measured values.
        jerkiness_values = [item.dynamic_jerkiness for item in aligned_group if item.dynamic_jerkiness is not None]
        note.dynamic_jerkiness = (
            round(sum(jerkiness_values) / len(jerkiness_values), 6) if jerkiness_values else None
        )
        note.tempo_evenness = round(sum(item.tempo_evenness or 0.0 for item in aligned_group) / len(aligned_group), 6)
        note.tempo_ratio_delta = round(
            sum(item.tempo_ratio_delta or 0.0 for item in aligned_group) / len(aligned_group),
            6,
        )
        note.cluster_id = aligned_group[0].cluster_id
        note.expected_start_time = round(
            sum(item.expected_start_time or note.onset for item in aligned_group) / len(aligned_group),
            6,
        )

    return PerformanceDetailResponse(
        practice_id=practice_id,
        reference_id=reference_id,
        practice_filename=practice.filename,
        reference_title=reference.title,
        performance_notes=performance_notes,
        reference_notes=reference_notes,
        aggregate_stats=precomputed_stats
        if precomputed_stats is not None
        else performance_analyzer.aggregate_performance_stats(
            performance_notes,
            reference_notes=to_reference_events(reference.notes) if include_match_counts else None,
            segment_stats=segment_stats,
        ),
    )


@router.get("/{practice_id}/segments/{segment_id}/notes", response_model=SegmentNotesWindowResponse)
def get_segment_notes_window(
    practice_id: str,
    segment_id: str,
    start_time: float = Query(ge=0),
    end_time: float = Query(gt=0),
    db: Session = Depends(get_db),
) -> SegmentNotesWindowResponse:
    segment = db.get(Segment, segment_id)
    if segment is None or segment.practice_id != practice_id:
        raise NotFoundError(
            code="segment_not_found",
            message=f"Segment '{segment_id}' not found for practice.",
        )

    repository = PracticeRepository(db)
    rows = repository.get_notes_in_time_window(
        segment_id=segment_id,
        start_time_ms=start_time,
        end_time_ms=end_time,
    )
    return SegmentNotesWindowResponse(
        segment_id=segment_id,
        start_time=start_time,
        end_time=end_time,
        items=[performance_row_to_aligned(row) for row in rows],
    )


def _segment_to_schema(segment: Segment) -> SegmentBoundary:
    return SegmentBoundary(
        segment_id=segment.id,
        reference_id=segment.reference_id,
        start_time=segment.start_time,
        end_time=segment.end_time,
        confidence_score=segment.confidence_score or 0.0,
        aggregate_stats=AggregateStats(**segment.aggregate_stats) if segment.aggregate_stats else None,
    )


def _reference_note_to_aligned(note: ReferenceNote) -> AlignedNote:
    return AlignedNote(
        note_id=note.id,
        pitch=note.pitch,
        onset=note.onset,
        duration=note.duration,
        velocity=note.velocity,
        ref_note_index=note.note_index,
        cluster_id=note.cluster_id,
    )

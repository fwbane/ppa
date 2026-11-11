"""Practice ingestion and analytical retrieval endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import tempfile

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.alignment.base import ReferencePiece as AlignerReferencePiece
from app.alignment.pattern_matching import detect_patterns
from app.api.dependencies import get_db
from app.core.errors import NotFoundError, ProcessingError
from app.db.models import PerformanceNote, PracticeSession, ReferenceNote, ReferencePiece, Segment
from app.repositories.practice_repository import PracticeRepository
from app.repositories.reference_repository import ReferenceRepository
from app.schemas.note import AggregateStats, AlignedNote, NoteEvent, SegmentBoundary, SegmentNotesWindowResponse
from app.schemas.practice import (
    AddSegmentRequest,
    AddSegmentResponse,
    PerformanceDetailResponse,
    PracticeDetailResponse,
    PracticeListResponse,
    PracticeSummary,
    PracticeUploadAcceptedResponse,
)
from app.services.midi_processor import MidiProcessingError, MidiProcessor
from app.services.performance_analyzer import PerformanceAnalyzer
from app.services.pattern_reference_service import resolve_pattern_reference
from app.services.segmentation_service import SegmentationService
from app.services.storage import StorageService

router = APIRouter(prefix="/practices", tags=["practices"])
logger = logging.getLogger(__name__)

# Segments recognizing different references (e.g. a piece's right- and
# left-hand arpeggio, which share most of their notes) whose time spans
# overlap by at least this fraction of the shorter segment's duration are
# treated as the same recognized event -- see _consolidate_overlapping_recognitions.
_CROSS_REFERENCE_OVERLAP_RATIO = 0.8

_storage_service = StorageService(str((Path(tempfile.gettempdir()) / "ppa2-practice-uploads").resolve()))
_segmentation_service = SegmentationService()
_performance_analyzer = PerformanceAnalyzer()


@router.post("/upload", response_model=PracticeUploadAcceptedResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_practice(
    file: UploadFile = File(...),
    # The browser's File.lastModified for the selected file (ms since epoch),
    # if the client sends it -- reflects the original file's OS modified time,
    # which is usually the actual practice date, unlike server upload time.
    client_modified_at: float | None = Form(default=None),
    db: Session = Depends(get_db),
) -> PracticeUploadAcceptedResponse:
    content = await file.read()
    logger.info("practice_upload_started filename=%s size_bytes=%s", file.filename or "practice.mid", len(content))
    if not content:
        raise ProcessingError(code="empty_upload", message="Practice upload is empty.", status_code=400)

    stored_upload = _storage_service.save_practice_upload(file.filename or "practice.mid", content)
    try:
        notes, metadata = MidiProcessor(stored_upload.absolute_path).extract_notes_with_metadata()
    except MidiProcessingError as exc:
        raise ProcessingError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc

    practice = PracticeSession(
        filename=stored_upload.original_filename,
        duration_ms=metadata.total_duration_ms,
        audio_url=stored_upload.absolute_path,
        performed_at=_infer_performed_at(stored_upload.original_filename, client_modified_at),
    )
    db.add(practice)
    db.flush()

    references = db.scalars(select(ReferencePiece).order_by(ReferencePiece.created_at.asc())).all()
    aligner_library = [
        AlignerReferencePiece(
            reference_id=reference.id,
            notes=_to_reference_events(reference.notes),
            title=reference.title,
            timing_metadata=reference.timing_metadata,
        )
        for reference in references
        if reference.notes
    ]
    boundaries = _segmentation_service.detect_segments(notes, aligner_library)
    boundaries.extend(_pattern_boundaries(db=db, practice_notes=notes))
    boundaries.sort(key=lambda boundary: (boundary.start_time, -boundary.confidence_score))
    reference_by_id = {reference.id: reference for reference in db.scalars(select(ReferencePiece)).all()}
    seen_boundaries: set[tuple[str, float, float]] = set()
    touched_reference_ids: set[str] = set()
    for boundary in boundaries:
        boundary_key = (
            boundary.reference_id,
            round(boundary.start_time, 3),
            round(boundary.end_time, 3),
        )
        if boundary_key in seen_boundaries:
            continue
        seen_boundaries.add(boundary_key)
        touched_reference_ids.add(boundary.reference_id)
        _persist_segment_with_metrics(
            db=db,
            practice=practice,
            practice_notes=notes,
            boundary=boundary,
            reference_notes=_reference_notes_for_id(db, boundary.reference_id),
            reference_title=(
                reference_by_id[boundary.reference_id].title
                if boundary.reference_id in reference_by_id
                else None
            ),
            reference_timing_metadata=(
                reference_by_id[boundary.reference_id].timing_metadata
                if boundary.reference_id in reference_by_id
                else None
            ),
        )

    dropped_segment_count = _consolidate_overlapping_recognitions(db=db, practice=practice)

    _recompute_practice_aggregate_stats(db=db, practice=practice)
    for reference_id in touched_reference_ids:
        _recompute_reference_aggregate_stats(db=db, reference_id=reference_id)
        _recompute_reference_note_averages(db=db, reference_id=reference_id)
    db.commit()
    logger.info(
        "practice_upload_completed practice_id=%s segments=%s notes=%s",
        practice.id,
        len(boundaries) - dropped_segment_count,
        len(notes),
    )
    return PracticeUploadAcceptedResponse(practice_id=practice.id, status="processing")


@router.get("", response_model=PracticeListResponse)
def list_practices(
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PracticeListResponse:
    repository = PracticeRepository(db)
    practices, total = repository.get_paginated_practices(limit=limit, offset=offset)

    items: list[PracticeSummary] = []
    for practice in practices:
        detected_references_count = int(
            db.scalar(
                select(func.count(func.distinct(Segment.reference_id))).where(Segment.practice_id == practice.id)
            )
            or 0
        )
        # aggregate_stats is computed once whenever this practice's segments
        # change (see _recompute_practice_aggregate_stats) -- not recomputed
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
            )
        )

    return PracticeListResponse(items=items, limit=limit, offset=offset, total=total)


@router.get("/{practice_id}", response_model=PracticeDetailResponse)
def get_practice_detail(practice_id: str, db: Session = Depends(get_db)) -> PracticeDetailResponse:
    practice = db.get(PracticeSession, practice_id)
    if practice is None:
        raise NotFoundError(
            code="practice_not_found",
            message=f"Practice '{practice_id}' not found.",
        )

    notes = _read_practice_notes(practice)
    segments = db.scalars(
        select(Segment).where(Segment.practice_id == practice_id).order_by(Segment.start_time.asc(), Segment.id.asc())
    ).all()
    return PracticeDetailResponse(
        practice_id=practice.id,
        performed_at=practice.performed_at,
        filename=practice.filename,
        duration_ms=practice.duration_ms,
        audio_url=practice.audio_url,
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
        _recompute_reference_aggregate_stats(db=db, reference_id=reference_id)
        _recompute_reference_note_averages(db=db, reference_id=reference_id)
    db.commit()

    if audio_path:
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

    notes = _read_practice_notes(practice)
    boundary = SegmentBoundary(
        reference_id=payload.reference_id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        confidence_score=1.0,
    )
    _persist_segment_with_metrics(
        db=db,
        practice=practice,
        practice_notes=notes,
        boundary=boundary,
        reference_notes=_to_reference_events(reference.notes),
        reference_title=reference.title,
        reference_timing_metadata=reference.timing_metadata,
    )
    _recompute_practice_aggregate_stats(db=db, practice=practice)
    _recompute_reference_aggregate_stats(db=db, reference_id=payload.reference_id)
    _recompute_reference_note_averages(db=db, reference_id=payload.reference_id)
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

    old_reference_id = segment.reference_id
    segment.reference_id = payload.reference_id
    segment.start_time = payload.start_time
    segment.end_time = payload.end_time
    segment.confidence_score = 1.0
    db.query(PerformanceNote).filter(PerformanceNote.segment_id == segment.id).delete()
    db.flush()

    notes = _read_practice_notes(practice)
    boundary = SegmentBoundary(
        reference_id=payload.reference_id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        confidence_score=1.0,
    )
    _recompute_and_persist_performance_notes(
        db=db,
        segment=segment,
        practice_notes=notes,
        boundary=boundary,
        reference_notes=_to_reference_events(reference.notes),
        reference_title=reference.title,
        reference_timing_metadata=reference.timing_metadata,
    )
    _recompute_practice_aggregate_stats(db=db, practice=practice)
    _recompute_reference_aggregate_stats(db=db, reference_id=payload.reference_id)
    _recompute_reference_note_averages(db=db, reference_id=payload.reference_id)
    if old_reference_id != payload.reference_id:
        _recompute_reference_aggregate_stats(db=db, reference_id=old_reference_id)
        _recompute_reference_note_averages(db=db, reference_id=old_reference_id)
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
    _recompute_practice_aggregate_stats(db=db, practice=practice)
    _recompute_reference_aggregate_stats(db=db, reference_id=reference_id)
    _recompute_reference_note_averages(db=db, reference_id=reference_id)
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

    segment_ids = db.scalars(
        select(Segment.id)
        .where(Segment.practice_id == practice_id, Segment.reference_id == reference_id)
        .order_by(Segment.start_time.asc())
    ).all()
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
        performance_notes=[_performance_row_to_aligned(row) for row in performance_rows],
        # Match-classification counts (matched/wrong/missed/extra) don't have a
        # clean meaning once multiple takes are pooled together -- e.g. a note
        # matched in one take and missed in another would double-count against
        # a single reference note total. Only the single-take, segment-scoped
        # endpoint below reports them.
        include_match_counts=len(segment_ids) <= 1,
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

    performance_rows = db.scalars(
        select(PerformanceNote)
        .where(PerformanceNote.segment_id == segment_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()
    return _build_performance_detail_response(
        practice_id=practice_id,
        reference_id=segment.reference_id,
        reference=reference,
        performance_notes=[_performance_row_to_aligned(row) for row in performance_rows],
        # Already computed once and persisted when the segment's notes were
        # last (re)aligned -- reuse it instead of rolling the stats up again.
        precomputed_stats=AggregateStats(**segment.aggregate_stats) if segment.aggregate_stats else None,
    )


def _build_performance_detail_response(
    *,
    practice_id: str,
    reference_id: str,
    reference: ReferencePiece,
    performance_notes: list[AlignedNote],
    include_match_counts: bool = True,
    precomputed_stats: AggregateStats | None = None,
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
        note.dynamic_jerkiness = round(
            sum(item.dynamic_jerkiness or 0.0 for item in aligned_group) / len(aligned_group),
            6,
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
        performance_notes=performance_notes,
        reference_notes=reference_notes,
        aggregate_stats=precomputed_stats
        if precomputed_stats is not None
        else _performance_analyzer.aggregate_performance_stats(
            performance_notes,
            reference_notes=_to_reference_events(reference.notes) if include_match_counts else None,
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
        items=[_performance_row_to_aligned(row) for row in rows],
    )


def _persist_segment_with_metrics(
    *,
    db: Session,
    practice: PracticeSession,
    practice_notes: list[NoteEvent],
    boundary: SegmentBoundary,
    reference_notes: list[NoteEvent],
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
) -> Segment:
    segment = Segment(
        practice_id=practice.id,
        reference_id=boundary.reference_id,
        start_time=boundary.start_time,
        end_time=boundary.end_time,
        confidence_score=boundary.confidence_score,
    )
    db.add(segment)
    db.flush()

    _recompute_and_persist_performance_notes(
        db=db,
        segment=segment,
        practice_notes=practice_notes,
        boundary=boundary,
        reference_notes=reference_notes,
        reference_title=reference_title,
        reference_timing_metadata=reference_timing_metadata,
    )
    return segment


def _recompute_and_persist_performance_notes(
    *,
    db: Session,
    segment: Segment,
    practice_notes: list[NoteEvent],
    boundary: SegmentBoundary,
    reference_notes: list[NoteEvent],
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
) -> None:
    """(Re)compute alignment for ``segment`` and persist its PerformanceNote rows.

    Assumes any previously-persisted PerformanceNote rows for this segment
    have already been cleared by the caller (fresh segments have none).
    """
    mapping = _segmentation_service.align_segment_notes(
        practice_notes=practice_notes,
        segment=boundary,
        reference_notes=reference_notes,
        reference_title=reference_title,
    )
    aligned_notes = _performance_analyzer.calculate_note_metrics(
        practice_notes=practice_notes,
        reference_notes=reference_notes,
        alignment_map=mapping,
        reference_title=reference_title,
        reference_timing_metadata=reference_timing_metadata,
    )
    # Roll up the aggregate stats once, here, and persist them on the segment
    # -- callers (the practice detail response, the session table, etc.)
    # read this back as-is rather than recomputing per request.
    segment.aggregate_stats = _performance_analyzer.aggregate_performance_stats(
        aligned_notes,
        reference_notes=reference_notes,
    ).model_dump()
    for note in aligned_notes:
        db.add(
            PerformanceNote(
                segment_id=segment.id,
                pitch=note.pitch,
                onset=note.onset,
                duration=note.duration,
                velocity=note.velocity,
                mapped_ref_note_index=note.ref_note_index,
                expected_start_time=note.expected_start_time,
                cluster_id=note.cluster_id,
                signed_timing_error=note.signed_timing_error,
                pitch_mismatch_error=note.pitch_mismatch_error,
                duration_error=note.duration_error,
                dynamic_jerkiness=note.dynamic_jerkiness,
                tempo_evenness=note.tempo_evenness,
                tempo_ratio_delta=note.tempo_ratio_delta,
                error_cost=note.error_cost,
            )
        )


def _pattern_boundaries(*, db: Session, practice_notes: list[NoteEvent]) -> list[SegmentBoundary]:
    """Identify scale/arpeggio drills by interval pattern rather than by
    matching against one hand-authored reference file per key.

    A drill is fully described by its relative interval sequence (see
    ``app.alignment.pattern_catalog``), so one linear scan recognizes every
    key, start-octave and hand at once -- including combinations no reference
    file exists for, which ``resolve_pattern_reference`` then materializes on
    demand. Measured on the Tier-1 manifest file this matches the
    per-reference DP search's 12/12 identification with zero false positives
    across the 27 repertoire references, in ~80ms rather than ~6.7s.

    Emitted as ordinary ``SegmentBoundary`` candidates alongside
    ``detect_segments``' output rather than replacing it, so the existing
    confidence-ranked dedupe (``_consolidate_overlapping_recognitions``) still
    arbitrates when both paths recognize the same span. That keeps the two
    identification strategies comparable on real uploads while the DP path
    remains the safety net.
    """
    boundaries: list[SegmentBoundary] = []
    for match in detect_patterns(practice_notes):
        reference = resolve_pattern_reference(db, match)
        boundaries.append(
            SegmentBoundary(
                reference_id=reference.id,
                start_time=round(match.start_time, 3),
                end_time=round(max(match.end_time, match.start_time + 1.0), 3),
                confidence_score=round(min(max(match.confidence, 0.0), 1.0), 4),
            )
        )
    return boundaries


def _consolidate_overlapping_recognitions(*, db: Session, practice: PracticeSession) -> int:
    """Drop lower-quality segments whose time span (mostly) overlaps a
    higher-quality segment recognizing a different reference.

    Some reference pieces share the large majority of their notes (e.g. a
    piece's right- and left-hand arpeggio references), so a single played
    passage can score as a match against more than one of them. Once every
    candidate has been persisted with its confidence and alignment cost,
    keep only the best-scoring segment per overlapping span: highest
    confidence, breaking ties on lowest alignment cost.

    Returns the number of segments dropped.
    """
    segments = db.scalars(select(Segment).where(Segment.practice_id == practice.id)).all()
    if len(segments) < 2:
        return 0

    ordered = sorted(segments, key=_segment_consolidation_key)
    kept: list[Segment] = []
    dropped = 0
    for candidate in ordered:
        if any(_segments_mostly_overlap(candidate, other) for other in kept):
            db.delete(candidate)
            dropped += 1
            continue
        kept.append(candidate)

    if dropped:
        db.flush()
    return dropped


def _segment_consolidation_key(segment: Segment) -> tuple[float, float, float, float]:
    confidence = segment.confidence_score if segment.confidence_score is not None else 0.0
    alignment_cost = (segment.aggregate_stats or {}).get("alignment_cost")
    if alignment_cost is None:
        alignment_cost = float("inf")
    return (-confidence, alignment_cost, segment.start_time, segment.end_time)


def _segments_mostly_overlap(first: Segment, second: Segment) -> bool:
    overlap = min(first.end_time, second.end_time) - max(first.start_time, second.start_time)
    if overlap <= 0:
        return False
    shorter_duration = min(first.end_time - first.start_time, second.end_time - second.start_time)
    if shorter_duration <= 0:
        return False
    return (overlap / shorter_duration) >= _CROSS_REFERENCE_OVERLAP_RATIO


def _recompute_practice_aggregate_stats(*, db: Session, practice: PracticeSession) -> None:
    """Roll up AggregateStats across every segment's performance notes for
    ``practice`` and persist it on the practice row.

    Called once from each of the segment-mutating endpoints above
    (upload, add, update, delete) -- list_practices reads this back as-is
    rather than re-aggregating raw notes on every request.
    """
    db.flush()
    perf_notes = _performance_notes_for_practice(db, practice.id)
    practice.aggregate_stats = (
        _performance_analyzer.aggregate_performance_stats(perf_notes).model_dump() if perf_notes else None
    )


def _recompute_reference_aggregate_stats(*, db: Session, reference_id: str) -> None:
    """Roll up AggregateStats across every segment that plays this reference,
    across every practice, and persist it on the reference row.

    Called from the same segment-mutating endpoints as
    _recompute_practice_aggregate_stats above -- list_references reads this
    back as-is rather than re-aggregating raw notes on every request.
    """
    db.flush()
    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        return
    perf_notes = _performance_notes_for_reference(db, reference_id)
    reference.aggregate_stats = (
        _performance_analyzer.aggregate_performance_stats(perf_notes).model_dump() if perf_notes else None
    )


def _recompute_reference_note_averages(*, db: Session, reference_id: str) -> None:
    """Roll up per-(reference_id, ref_note_index) historical error averages
    and persist them on the reference row.

    Called from the same segment-mutating endpoints as
    _recompute_reference_aggregate_stats above -- get_reference_detail reads
    this back as-is rather than re-aggregating raw notes on every request.
    """
    db.flush()
    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        return
    reference.note_averages = ReferenceRepository(db).get_historical_note_averages(reference_id)


_FILENAME_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?!\d)")


def _parse_date_from_filename(filename: str) -> datetime | None:
    """Extract a leading YYYYMMDD date from a filename, e.g. ``20250202_practice.mid``."""
    match = _FILENAME_DATE_RE.match(filename)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        return None


def _infer_performed_at(
    filename: str,
    client_modified_at: float | None,
    *,
    file_created_at: float | None = None,
) -> datetime:
    """Best-effort practice date: browser file mtime, then filename, then file
    creation time, then upload time.

    Upload time (the default if no other source is available/valid) is
    almost never the actual practice date -- it's just when the file
    happened to be uploaded to this app.
    """
    if client_modified_at:
        try:
            from_mtime = datetime.fromtimestamp(client_modified_at / 1000.0, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            from_mtime = None
        if from_mtime is not None and 1990 <= from_mtime.year <= datetime.now(timezone.utc).year + 1:
            return from_mtime

    from_filename = _parse_date_from_filename(filename)
    if from_filename is not None:
        return from_filename

    if file_created_at:
        try:
            from_created = datetime.fromtimestamp(file_created_at, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            from_created = None
        if from_created is not None and 1990 <= from_created.year <= datetime.now(timezone.utc).year + 1:
            return from_created

    return datetime.now(timezone.utc)


def _read_practice_notes(practice: PracticeSession) -> list[NoteEvent]:
    if not practice.audio_url:
        return []
    midi_path = Path(practice.audio_url)
    if not midi_path.exists():
        return []
    try:
        return MidiProcessor(str(midi_path)).extract_notes()
    except MidiProcessingError:
        return []


def _segment_to_schema(segment: Segment) -> SegmentBoundary:
    return SegmentBoundary(
        segment_id=segment.id,
        reference_id=segment.reference_id,
        start_time=segment.start_time,
        end_time=segment.end_time,
        confidence_score=segment.confidence_score or 0.0,
        aggregate_stats=AggregateStats(**segment.aggregate_stats) if segment.aggregate_stats else None,
    )


def _to_reference_events(reference_notes: list[ReferenceNote]) -> list[NoteEvent]:
    return [
        NoteEvent(
            note_id=f"ref-{note.note_index}",
            pitch=note.pitch,
            onset=note.onset,
            duration=note.duration,
            velocity=note.velocity,
        )
        for note in sorted(reference_notes, key=lambda item: item.note_index)
    ]


def _reference_notes_for_id(db: Session, reference_id: str) -> list[NoteEvent]:
    rows = db.scalars(
        select(ReferenceNote)
        .where(ReferenceNote.reference_id == reference_id)
        .order_by(ReferenceNote.note_index.asc())
    ).all()
    return _to_reference_events(rows)


def _performance_row_to_aligned(row: PerformanceNote) -> AlignedNote:
    return AlignedNote(
        note_id=row.id,
        pitch=row.pitch,
        onset=row.onset,
        duration=row.duration,
        velocity=row.velocity,
        ref_note_index=row.mapped_ref_note_index,
        expected_start_time=row.expected_start_time,
        segment_id=row.segment_id,
        cluster_id=row.cluster_id,
        signed_timing_error=row.signed_timing_error,
        pitch_mismatch_error=row.pitch_mismatch_error,
        duration_error=row.duration_error,
        dynamic_jerkiness=row.dynamic_jerkiness,
        tempo_evenness=row.tempo_evenness,
        tempo_ratio_delta=row.tempo_ratio_delta,
        error_cost=row.error_cost,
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


def _performance_notes_for_practice(db: Session, practice_id: str) -> list[AlignedNote]:
    rows = db.scalars(
        select(PerformanceNote)
        .join(Segment, Segment.id == PerformanceNote.segment_id)
        .where(Segment.practice_id == practice_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()
    return [_performance_row_to_aligned(row) for row in rows]


def _performance_notes_for_reference(db: Session, reference_id: str) -> list[AlignedNote]:
    rows = db.scalars(
        select(PerformanceNote)
        .join(Segment, Segment.id == PerformanceNote.segment_id)
        .where(Segment.reference_id == reference_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()
    return [_performance_row_to_aligned(row) for row in rows]


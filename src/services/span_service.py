"""Span mutation service for add/update operations."""

import uuid
from typing import Any

from fastapi import HTTPException, status

from ..common import get_logger
from ..dtw import get_refined_threshold
from ..load_midi import load_midi_notes
from ..note import serialize_notes
from ..performance import Performance
from ..repositories import ReferenceRepository, SessionRepository
from ..session import Session
from ..session_analysis import refine_match
from .path_service import resolve_session_file_path

logger = get_logger(__name__)


def ensure_span_id(span: dict[str, Any]) -> dict[str, Any]:
    if "span_id" not in span or not span["span_id"]:
        span["span_id"] = str(uuid.uuid4())
    return span


def ensure_spans_have_ids(spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [ensure_span_id(span) for span in spans]


class SpanService:
    """Handles span add/update workflows and keeps API routes thin."""

    def __init__(
        self,
        session_repo: SessionRepository,
        reference_repo: ReferenceRepository,
    ) -> None:
        self.session_repo = session_repo
        self.reference_repo = reference_repo

    def add_span(
        self, session_id: int, ref_id: int, start_time: float, end_time: float
    ) -> dict[str, Any]:
        existing_session = self.session_repo.get(session_id)
        if not existing_session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )
        ref_data = self.reference_repo.get(ref_id)
        if not ref_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {ref_id} not found",
            )

        session_file_path = resolve_session_file_path(existing_session["filename"])
        session = Session(
            performance_file_path=session_file_path,
            session_id=session_id,
            skip_auto_save=True,
        )
        if not session.performance_notes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No session notes available for alignment",
            )

        start_idx = self._find_start_index(session.performance_notes, start_time)
        end_idx = self._find_end_index(session.performance_notes, end_time)
        if start_idx >= end_idx:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid time range: start_time {start_time} >= end_time {end_time} or no notes found in range",
            )
        selected_note_count = end_idx - start_idx + 1
        logger.info(
            "Span add request session=%s ref=%s time_range=(%.3f, %.3f) note_range=(%s, %s) selected_notes=%s",
            session_id,
            ref_id,
            start_time,
            end_time,
            start_idx,
            end_idx,
            selected_note_count,
        )
        if selected_note_count < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected range is too small. Please select a larger window with multiple notes.",
            )

        reference_notes = load_midi_notes(ref_data["filename"])
        threshold = get_refined_threshold(ref_data["filename"])
        result = refine_match(
            reference_notes=reference_notes,
            performance_notes=session.performance_notes,
            start_idx=start_idx,
            end_idx=end_idx,
            ref_id=ref_id,
            threshold_value=threshold,
        )
        if not result.is_valid:
            logger.info(
                "Span add alignment invalid session=%s ref=%s threshold=%s",
                session_id,
                ref_id,
                threshold,
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to create alignment for the span. The time range may not match the reference piece.",
            )
        min_notes_required = max(3, min(12, len(reference_notes) // 8))
        if result.num_notes_matched < min_notes_required:
            logger.info(
                "Rejecting short refined span for session %s ref %s: matched=%s selected=%s threshold=%s",
                session_id,
                ref_id,
                result.num_notes_matched,
                selected_note_count,
                threshold,
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Alignment was too short to be reliable. "
                    "Please select a wider time range and try again."
                ),
            )

        performance = Performance(
            ref_id=ref_id,
            session_id=session_id,
            perf_notes=session.performance_notes[
                result.perf_start : result.perf_end + 1
            ],
            reference_notes=reference_notes,
            alignment_result=result,
        )
        performance.process_dtw_results()

        analysis_results = {
            "dtw_cost": result.cost,
            "avg_tempo_ratio": 1.0,
            "matched_count": result.matched_count,
            "missed_count": result.missed_count,
            "additional_count": result.additional_count,
            "num_notes": result.num_notes,
            "normalized_dtw_cost": result.normalized_dtw_cost,
            "num_right_notes": result.num_right_notes,
            "percent_right_notes": result.percent_right_notes,
            "num_wrong_notes": result.num_wrong_notes,
            "num_extra_notes": result.num_extra_notes,
            "num_missed_notes": result.num_missed_notes,
            "notes_per_second": result.notes_per_second,
            "avg_absolute_duration_error": result.avg_absolute_duration_error,
            "avg_absolute_tempo_evenness": result.avg_absolute_tempo_evenness,
            "avg_absolute_dynamic_jerkiness": result.avg_absolute_dynamic_jerkiness,
            "togetherness_score": result.togetherness_score,
            "average_onset_error": result.average_onset_error,
            "timing_stats": result.detailed_stats.get("timing_stats", {}),
            "dynamics_stats": result.detailed_stats.get("dynamics_stats", {}),
            "evenness_stats": result.detailed_stats.get("evenness_stats", {}),
            "velocity_stats": result.detailed_stats.get("velocity_stats", {}),
            "duration_stats": result.detailed_stats.get("duration_stats", {}),
            "notes": serialize_notes(performance.performance_notes),
            "reference_notes": serialize_notes(performance.reference_notes),
        }

        new_span = {
            "span_id": result.span_id or str(uuid.uuid4()),
            "ref_id": ref_id,
            "ref_title": ref_data.get("title", f"Reference {ref_id}"),
            "start_note_index": result.perf_start,
            "end_note_index": result.perf_end,
            "start_time": result.start_time,
            "end_time": result.end_time,
            "analysis_results": analysis_results,
        }
        existing_spans = existing_session.get("spans", [])
        existing_spans.append(new_span)
        success = self.session_repo.update_spans(session_id, existing_spans)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save new span to database",
            )
        return {"message": "Span added successfully", "span": new_span}

    @staticmethod
    def _find_start_index(notes: list[Any], start_time: float) -> int:
        """Find first note that overlaps or follows the requested start time."""
        for i, note in enumerate(notes):
            if note.end_time >= start_time:
                return i
        return len(notes) - 1

    @staticmethod
    def _find_end_index(notes: list[Any], end_time: float) -> int:
        """Find last note that overlaps or precedes the requested end time."""
        for i in range(len(notes) - 1, -1, -1):
            if notes[i].start_time <= end_time:
                return i
        return 0

    def update_spans(
        self, session_id: int, spans: list[dict[str, Any]]
    ) -> dict[str, Any]:
        existing_session = self.session_repo.get(session_id)
        if not existing_session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )
        # Keep this endpoint deterministic: ids are normalized and full span objects are persisted.
        payload = ensure_spans_have_ids(spans)
        success = self.session_repo.update_spans(session_id, payload)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update session spans",
            )
        return {
            "message": "Session spans updated successfully",
            "session_id": session_id,
        }

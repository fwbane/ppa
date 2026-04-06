"""Visualization service and strategy dispatch."""

from typing import Any

from fastapi import HTTPException, status

from ..common import get_logger
from ..load_midi import load_midi_notes
from ..note import Note
from ..repositories import ReferenceRepository, SessionRepository
from ..visualization import (
    VisualizationResponse,
    VisualizationType,
    _build_cluster_viz,
    _build_duration_viz,
    _build_dynamics_viz,
    _build_evenness_viz,
    _build_pitch_viz,
    _build_reference_viz,
    _build_timing_viz,
    _build_velocity_viz,
)

logger = get_logger(__name__)


class VisualizationService:
    """Builds visualization payloads from span/reference data."""

    def __init__(
        self,
        session_repo: SessionRepository,
        reference_repo: ReferenceRepository,
    ) -> None:
        self.session_repo = session_repo
        self.reference_repo = reference_repo

    def build_performance_visualization(
        self,
        session_id: int,
        performance_id: int,
        visualization_type: VisualizationType,
    ) -> VisualizationResponse:
        span = self.session_repo.get_span(session_id, performance_id)
        if not span:
            session = self.session_repo.get(session_id)
            if not session:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Session {session_id} not found",
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Performance {performance_id} not found for session {session_id}",
            )
        self._ensure_reference_notes(span)

        return self._dispatch(span, visualization_type)

    def build_reference_visualization(
        self,
        reference_id: int,
        visualization_type: VisualizationType,
    ) -> VisualizationResponse:
        ref = self.reference_repo.get(reference_id)
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        try:
            cached_ref_notes = self.reference_repo.notes(reference_id)
            if cached_ref_notes:
                reference_notes = [
                    Note(
                        pitch=n["pitch"],
                        start_time=n["start_time"],
                        end_time=n["end_time"],
                        velocity=n["velocity"],
                        duration=n.get("duration", n["end_time"] - n["start_time"]),
                        cluster_id=n.get("cluster_id", -1),
                        previous_time_offset=n.get("previous_time_offset", 0.0),
                        next_time_offset=n.get("next_time_offset", 0.0),
                    )
                    for n in cached_ref_notes
                ]
            else:
                reference_notes = load_midi_notes(ref["filename"])
        except Exception as exc:
            logger.error("Failed to load reference MIDI for visualization: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to load reference MIDI for visualization",
            ) from exc

        aggregates = self.reference_repo.aggregate_note_stats(reference_id)
        return _build_reference_viz(reference_notes, aggregates, visualization_type)

    def _ensure_reference_notes(self, span: dict[str, Any]) -> None:
        analysis_results = span.get("analysis_results") or {}
        if analysis_results.get("reference_notes"):
            return
        ref_id = span.get("ref_id")
        if not ref_id:
            analysis_results["reference_notes"] = []
            span["analysis_results"] = analysis_results
            return
        cached_ref_notes = self.reference_repo.notes(ref_id)
        if not cached_ref_notes:
            ref_data = self.reference_repo.get(ref_id)
            cached_ref_notes = []
            if ref_data and ref_data.get("filename"):
                try:
                    midi_notes = load_midi_notes(ref_data["filename"])
                    cached_ref_notes = [
                        {
                            "pitch": int(n.pitch),
                            "start_time": float(n.start_time),
                            "end_time": float(n.end_time),
                            "velocity": int(n.velocity),
                            "duration": float(n.end_time - n.start_time),
                        }
                        for n in midi_notes
                    ]
                except Exception as exc:
                    logger.warning(
                        "Could not load reference MIDI for ref_id %s: %s",
                        ref_id,
                        exc,
                    )
        analysis_results["reference_notes"] = [
            {
                "pitch": int(n.get("pitch", 0)),
                "start_time": float(n.get("start_time", 0.0)),
                "end_time": float(n.get("end_time", 0.0)),
                "velocity": int(n.get("velocity", 0)),
                "duration": float(n.get("end_time", 0.0) - n.get("start_time", 0.0)),
                "match_type": "unaligned",
            }
            for n in cached_ref_notes
        ]
        perf_notes = analysis_results.get("notes") or []
        matched_ref_indices = {
            pn.get("ref_note_index", -1)
            for pn in perf_notes
            if pn.get("ref_note_index", -1) >= 0 and pn.get("match_type") == "matched"
        }
        for idx, ref_note in enumerate(analysis_results["reference_notes"]):
            ref_note["match_type"] = (
                "matched" if idx in matched_ref_indices else "missed"
            )
        span["analysis_results"] = analysis_results

    @staticmethod
    def _dispatch(
        span: dict[str, Any], visualization_type: VisualizationType
    ) -> VisualizationResponse:
        strategies = {
            VisualizationType.TIMING: _build_timing_viz,
            VisualizationType.DYNAMICS: _build_dynamics_viz,
            VisualizationType.PITCH: _build_pitch_viz,
            VisualizationType.DURATION: _build_duration_viz,
            VisualizationType.EVENNESS: _build_evenness_viz,
            VisualizationType.VELOCITY: _build_velocity_viz,
            VisualizationType.CLUSTER: _build_cluster_viz,
        }
        strategy = strategies.get(visualization_type)
        if not strategy:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown visualization type: {visualization_type}",
            )
        return strategy(span)

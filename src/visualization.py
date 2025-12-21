from pydantic import BaseModel
from .note import Note, _coerce_notes, _normalized_time_fields

from typing import List
from enum import Enum
COLORS = {
    "+++": "#CD1919",
    "++": "#A52D2D",
    "+": "#7D4141",
    "0":"#555555",
    "-" :"#41417D",
    "--": "#2D2DA5",
    "---": "#1919CD"
}
class VisualizationType(str, Enum):
    """Supported visualization flavors for the performance view model."""

    TIMING = "timing"
    DYNAMICS = "dynamics"
    DURATION = "duration"
    PITCH = "pitch"

class NoteViewModel(BaseModel):
    """Frontend-facing representation of a note with styling metadata."""

    pitch: int
    start_time: float
    end_time: float
    velocity: int
    color: str
    opacity: float
    hover_text: str


class VisualizationResponse(BaseModel):
    """Payload returned by the visualization endpoint."""

    visualization_type: VisualizationType
    reference_notes: List[NoteViewModel]
    performance_notes: List[NoteViewModel]


def _note_to_view_model(
    note,
    *,
    color: str,
    opacity: float = 1.0,
    hover_text: str = "",
) -> NoteViewModel:
    """Map Note (or dict) representation to the frontend-facing view model."""
    start_time, end_time = _normalized_time_fields(note)
    if isinstance(note, Note):
        pitch = int(note.pitch)
        velocity = int(note.velocity)
    else:
        pitch = int(note.get("pitch", 0))
        velocity = int(note.get("velocity", 0) or 0)
    return NoteViewModel(
        pitch=pitch,
        start_time=start_time,
        end_time=end_time,
        velocity=velocity,
        color=color,
        opacity=float(opacity),
        hover_text=hover_text or "",
    )


def _build_reference_views(reference_notes: List[dict]) -> List[NoteViewModel]:
    """Build view models for reference notes (neutral styling)."""
    views: List[NoteViewModel] = []
    for ref_note in _coerce_notes(reference_notes):
        start_time, end_time = _normalized_time_fields(ref_note)
        hover_text = f"Reference pitch {ref_note.pitch}"
        if ref_note.match_type == "missed":
            color = "#9e9e9e"
            hover_text += " - Missed"
        else:
            color = "#555555"
        views.append(
            NoteViewModel(
                pitch=int(ref_note.pitch),
                start_time=start_time,
                end_time=end_time,
                velocity=int(ref_note.velocity),
                color=color,
                opacity=1.0,
                hover_text=hover_text,
            )
        )
    return views


def _build_timing_viz(span: dict) -> VisualizationResponse:
    """Build timing-focused visualization from a stored span."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    perf_views: List[NoteViewModel] = []

    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        timing_error = float(note.signed_timing_error or 0.0)

        if match_type == "missed":
            color = "#9e9e9e"
            opacity = 0.4
            hover = "Missed reference note"
        elif match_type == "additional":
            color = "#ffa726"
            opacity = 0.9
            hover = "Extra performance note"
        else:
            color = COLORS.get(note.timing_error_category)
            direction = "late" if timing_error > 0 else "early"
            hover = f"Timing {direction} by {timing_error * 1000:.0f} ms<br>Error category: {note.timing_error_category}"
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.TIMING,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )


def _build_dynamics_viz(span: dict) -> VisualizationResponse:
    """Build dynamics-focused visualization based on velocity deltas."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes or [])}
    perf_views: List[NoteViewModel] = []

    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_velocity = getattr(ref_by_index.get(ref_idx), "velocity", None)
        perf_velocity = int(note.velocity or 0)

        delta = perf_velocity - int(ref_velocity or perf_velocity)
        if match_type == "missed":
            color = "#9e9e9e"
            opacity = 0.4
            hover = "Missed reference note"
        elif match_type == "additional":
            color = "#ffa726"
            opacity = 0.9
            hover = "Extra performance note"
        else:
            if delta > 5:
                color = "#ff7043"  # louder than reference
            elif delta < -5:
                color = "#42a5f5"  # softer than reference
            else:
                color = "#66bb6a"  # close to reference
            hover = f"Velocity diff: {delta}"
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.DYNAMICS,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )

def _build_duration_viz(span: dict) -> VisualizationResponse:
    """Build duration-focused visualization."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    perf_views: List[NoteViewModel] = []

    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        error = note.duration_error

        if match_type == "additional":
            color = "#ffa726"
            opacity = 0.9
            hover = "Extra performance note"
        else:
            color = COLORS.get(note.duration_error_category)
            hover = (
                f"Duration diff: {error * 1000:.0f} ms<br>Error category: {note.duration_error_category}"
                if error
                else "Duration matched"
            )
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
            )
        )
    

    return VisualizationResponse(
        visualization_type=VisualizationType.DURATION,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )

def _build_pitch_viz(span: dict) -> VisualizationResponse:
    """Build pitch-focused visualization highlighting mismatches."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    perf_views: List[NoteViewModel] = []

    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        mismatch = int(note.pitch_mismatch_error or 0)

        if match_type == "missed":
            color = "#9e9e9e"
            opacity = 0.4
            hover = "Missed reference note"
        elif match_type == "additional":
            color = "#ffa726"
            opacity = 0.9
            hover = "Extra performance note"
        else:
            color = COLORS.get(note.pitch_error_category)
            hover = (
                f"Pitch diff: {mismatch} semitone(s)"
                if mismatch
                else "Pitch matched"
            )
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.PITCH,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )

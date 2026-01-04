import numpy as np
from pydantic import BaseModel
from .note import Note, _coerce_notes, _normalized_time_fields

from typing import List, Optional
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
    EVENNESS = "evenness"
    VELOCITY = "velocity"
    CLUSTER = "cluster"

class NoteViewModel(BaseModel):
    """Frontend-facing representation of a note with styling metadata."""

    pitch: int
    start_time: float
    end_time: float
    velocity: int
    color: str
    opacity: float
    hover_text: str
    ref_start_time: Optional[float] = None
    ref_end_time: Optional[float] = None


class VisualizationResponse(BaseModel):
    """Payload returned by the visualization endpoint."""

    visualization_type: VisualizationType
    reference_notes: List[NoteViewModel]
    performance_notes: List[NoteViewModel]




def _get_color_from_velocity(velocity: int, mean: float, std: float) -> str:
    """
    Maps velocity to a hex color using a Blue-Grey-Red gradient.
    Z <= -2: Max Blue (#1919CD)
    Z == 0:  Neutral Grey (#555555)
    Z >= 2:  Max Red (#CD1919)
    """
    if std < 1: std = 1
    
    # Calculate Z-score and clamp to [-2, 2]
    z = (velocity - mean) / std
    z_clamped = max(-2, min(2, z))

    # Define our color anchors as RGB tuples
    COLOR_BLUE = (25, 25, 205)   # #1919CD
    COLOR_GREY = (85, 85, 85)    # #555555
    COLOR_RED  = (205, 25, 25)   # #CD1919

    if z_clamped < 0:
        # Interpolate between Blue and Grey
        # normalized_diff is 0.0 at z=0 (Grey) and 1.0 at z=-2 (Blue)
        normalized_diff = abs(z_clamped) / 2
        r = int(COLOR_GREY[0] + (COLOR_BLUE[0] - COLOR_GREY[0]) * normalized_diff)
        g = int(COLOR_GREY[1] + (COLOR_BLUE[1] - COLOR_GREY[1]) * normalized_diff)
        b = int(COLOR_GREY[2] + (COLOR_BLUE[2] - COLOR_GREY[2]) * normalized_diff)
    else:
        # Interpolate between Grey and Red
        # normalized_diff is 0.0 at z=0 (Grey) and 1.0 at z=2 (Red)
        normalized_diff = z_clamped / 2
        r = int(COLOR_GREY[0] + (COLOR_RED[0] - COLOR_GREY[0]) * normalized_diff)
        g = int(COLOR_GREY[1] + (COLOR_RED[1] - COLOR_GREY[1]) * normalized_diff)
        b = int(COLOR_GREY[2] + (COLOR_RED[2] - COLOR_GREY[2]) * normalized_diff)

    return f"#{r:02x}{g:02x}{b:02x}"

def _note_to_view_model(
    note,
    *,
    color: str,
    opacity: float = 1.0,
    hover_text: str = "",
    ref_start_time: Optional[float] = None,
    ref_end_time: Optional[float] = None,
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
        ref_start_time=ref_start_time,
        ref_end_time=ref_end_time,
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
                ref_start_time=start_time,
                ref_end_time=end_time,
            )
        )
    return views


def _build_timing_viz(span: dict) -> VisualizationResponse:
    """Build timing-focused visualization from a stored span."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes or [])}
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

        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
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

    prev_velocity = 0
    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)
        ref_velocity = getattr(ref_note, "velocity", None)
        perf_velocity = int(note.velocity or 0)

        if prev_velocity == 0:
            delta = 0
            prev_velocity = perf_velocity
        else:
            delta = perf_velocity - prev_velocity

        if match_type == "additional":
            color = "#ffa726"
            opacity = 0.9
            hover = "Extra performance note"
        else:
            color = COLORS.get(note.dynamic_jerkiness_category)
            hover = f"Velocity diff: {delta}<br>Jerkiness: {note.dynamic_jerkiness}"
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.DYNAMICS,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )


def _build_velocity_viz(span: dict) -> VisualizationResponse:
    analysis = span.get("analysis_results") or {}
    performance_notes = _coerce_notes(analysis.get("notes") or [])
    reference_notes = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes)}

    # --- Calculate Population Stats ---
    velocities = [n.velocity for n in performance_notes]
    if not velocities:
        return VisualizationResponse(
            visualization_type=VisualizationType.VELOCITY,
            reference_notes=[],
            performance_notes=[],
        )

    mean_vel = np.mean(velocities)
    std_vel = np.std(velocities)

    perf_views = []
    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)

        perf_velocity = int(note.velocity or 0)

        if match_type == "additional":
            color = "#ffa726"  # Orange for extra notes
            opacity = 0.8
            hover = f"Extra Note<br>Velocity: {perf_velocity}"
        else:
            # 1. Calculate dynamic color based on Z-score
            color = _get_color_from_velocity(perf_velocity, mean_vel, std_vel)

            # 2. Calculate delta vs reference if available
            if ref_note:
                delta = perf_velocity - ref_note.velocity
                delta_str = f"{'+' if delta >= 0 else ''}{delta}"
            else:
                delta_str = "N/A"

            hover = (
                f"Velocity: {perf_velocity} ({delta_str} vs Ref)<br>"
                f"Jerkiness: {note.dynamic_jerkiness:.2f}"
            )
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.VELOCITY,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )


def _build_evenness_viz(span: dict) -> VisualizationResponse:
    """Build tempo evenness visualization based on onset offset ratios."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes or [])}
    perf_views: List[NoteViewModel] = []

    for note in performance_notes:
        match_type = str(note.match_type or "matched")
        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)

        if match_type == "additional":
            color = "#ffa726"
            opacity = 0.9
            hover = "Extra performance note"
        else:
            color = COLORS.get(note.tempo_evenness_category)
            hover = f"Tempo evenness: {note.tempo_evenness}<br>Error category: {note.tempo_evenness_category}"
            opacity = 1.0

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.EVENNESS,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )


def _build_duration_viz(span: dict) -> VisualizationResponse:
    """Build duration-focused visualization."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes or [])}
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

        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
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
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes or [])}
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
                f"Pitch diff: {mismatch} semitone(s)" if mismatch else "Pitch matched"
            )
            opacity = 1.0

        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=opacity,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.PITCH,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )


def _build_cluster_viz(span: dict) -> VisualizationResponse:
    """Build cluster-focused visualization highlighting chords."""
    analysis = span.get("analysis_results") or {}
    performance_notes: List[Note] = _coerce_notes(analysis.get("notes") or [])
    reference_notes: List[Note] = _coerce_notes(analysis.get("reference_notes") or [])

    reference_views = _build_reference_views(reference_notes)
    ref_by_index = {idx: note for idx, note in enumerate(reference_notes or [])}
    perf_views: List[NoteViewModel] = []

    # 1. Pre-calculate centroids for clusters
    cluster_groups = {}
    for note in performance_notes:
        cid = getattr(note, "cluster_id", -1)
        if cid >= 0:
            if cid not in cluster_groups:
                cluster_groups[cid] = []
            cluster_groups[cid].append(note)

    centroids = {
        cid: np.mean([n.start_time for n in notes]) for cid, notes in cluster_groups.items()
    }

    # 2. Map notes to view models with new coloring logic
    for note in performance_notes:
        cluster_id = getattr(note, "cluster_id", -1)
        if cluster_id >= 0:
            centroid = centroids[cluster_id]
            diff_ms = (note.start_time - centroid) * 1000

            if diff_ms > 25:
                color = COLORS["+++"]
            elif diff_ms > 15:
                color = COLORS["++"]
            elif diff_ms > 8:
                color = COLORS["+"]
            elif diff_ms < -25:
                color = COLORS["---"]
            elif diff_ms < -15:
                color = COLORS["--"]
            elif diff_ms < -8:
                color = COLORS["-"]
            else:
                color = COLORS["0"]

            hover = f"Cluster ID: {cluster_id}<br>Centroid offset: {diff_ms:+.1f} ms"
        else:
            color = "#9e9e9e"  # Light grey for single notes
            hover = "Single note"

        ref_idx = int(note.ref_note_index if note.ref_note_index is not None else -1)
        ref_note = ref_by_index.get(ref_idx)

        perf_views.append(
            _note_to_view_model(
                note,
                color=color,
                opacity=1.0,
                hover_text=hover,
                ref_start_time=ref_note.start_time if ref_note else None,
                ref_end_time=ref_note.end_time if ref_note else None,
            )
        )

    return VisualizationResponse(
        visualization_type=VisualizationType.CLUSTER,
        reference_notes=reference_views,
        performance_notes=perf_views,
    )

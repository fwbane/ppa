"""
FastAPI application for Piano Practice Analyzer.

Provides REST API endpoints for:
- Listing practice sessions
- Getting detailed session analysis
- Uploading and analyzing new sessions
- Managing reference library
"""

import os
import shutil
import tempfile
import uuid
from contextlib import asynccontextmanager
from enum import Enum
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware

from .common import get_logger
from .db_manager import (
    DB_PATH,
    add_reference_midi,
    get_all_references,
    get_reference_by_id,
    get_all_sessions,
    get_session_by_id,
    get_session_by_filename,
    init_db,
    update_reference,
    update_session_spans,
)
from .library_manager import scan_directory_for_references
from .session import Session
from .note import Note, serialize_notes
from .visualization import COLORS

logger = get_logger(__name__)


def ensure_span_id(span: dict) -> dict:
    """
    Ensure a span has a unique ID. If it doesn't have one, generate a new UUID.
    
    Args:
        span: Span dictionary
        
    Returns:
        Span dictionary with span_id field guaranteed
    """
    if "span_id" not in span or not span["span_id"]:
        span["span_id"] = str(uuid.uuid4())
    return span


def ensure_spans_have_ids(spans: List[dict]) -> List[dict]:
    """
    Ensure all spans in a list have unique IDs.
    
    Args:
        spans: List of span dictionaries
        
    Returns:
        List of spans with span_id fields guaranteed
    """
    return [ensure_span_id(span) for span in spans]


class DirectoryScanRequest(BaseModel):
    directory_path: str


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown events."""
    # Startup
    init_db(DB_PATH)
    logger.info("Database initialized")
    yield
    # Shutdown (if needed)
    pass


# Initialize FastAPI app
app = FastAPI(
    title="Piano Practice Analyzer API",
    description="API for analyzing piano practice sessions",
    version="1.0.0",
    lifespan=lifespan,
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",  # Vite default
        "http://localhost:3000",  # Alternative React port
        "http://127.0.0.1:5173",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": "Piano Practice Analyzer API", "version": "1.0.0"}


@app.get("/api/sessions")
async def get_sessions():
    """
    Get all practice sessions.
    Returns list of sessions with basic info for listing.
    """
    try:
        sessions = get_all_sessions(DB_PATH)
        return sessions
    except Exception as e:
        logger.error(f"Error retrieving practices: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving practices: {str(e)}",
        )


@app.get("/api/v1/sessions/{session_id}")
async def get_session(session_id: int):
    """
    Get detailed session analysis by ID.

    Returns session data with full performance analysis including:
    - Session metadata (id, timestamp, filename, duration)
    - Spans array with detected reference pieces
    - Each span includes analysis_results with:
      - DTW cost and statistics
      - Full note-level data (notes array) with pitch, timing, errors, etc.
      - Reference notes for comparison

    Args:
        session_id: Session ID
    """
    try:
        session_data = get_session_by_id(session_id, DB_PATH)

        if not session_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )

        # Return session data with full performance analysis
        # Format: { id, timestamp, filename, duration, spans: [{ ref_id, ref_title, ..., analysis_results: { notes: [...] } }] }
        return session_data
    except Exception as e:
        logger.error(f"Error retrieving session {session_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving session: {str(e)}",
        )


class AddSpanRequest(BaseModel):
    ref_id: int
    start_time: float
    end_time: float


@app.post("/api/v1/sessions/{session_id}/spans/add")
async def add_session_span_endpoint(
    session_id: int,
    request: AddSpanRequest,
):
    """
    Add a new span to a session with DTW alignment.
    
    Args:
        session_id: Session ID
        ref_id: Reference ID
        start_time: Start time in seconds
        end_time: End time in seconds
        
    Returns:
        Success message with created span data
    """
    try:
        # Get existing session
        existing_session = get_session_by_id(session_id, DB_PATH)
        if not existing_session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )

        ref_id = request.ref_id
        start_time = request.start_time
        end_time = request.end_time

        # Get reference data
        #TODO: Lol why do we not just have a get_reference_by_id function
        ref_data = get_reference_by_id(id=ref_id, db_path=DB_PATH)
        if not ref_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {ref_id} not found",
            )

        # Load session performance notes
        # The filename in the database should be the full path
        session_file_path = existing_session["filename"]
        
        # If it's just a filename (old format), try to find it in data/performance/
        if not os.path.isabs(session_file_path) and not os.path.exists(session_file_path):
            # Try data/performance/ directory
            performance_dir_path = os.path.join("data", "performance", os.path.basename(session_file_path))
            if os.path.exists(performance_dir_path):
                session_file_path = performance_dir_path
            else:
                # Try the filename as-is in current directory (backward compatibility)
                if not os.path.exists(session_file_path):
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Session file not found: {session_file_path}. Please re-upload the session file.",
                    )
        
        session = Session(
            performance_file_path=session_file_path,
            session_id=session_id,
            skip_auto_save=True,
        )

        # Find note indices from times
        # Find the first note that starts at or after start_time
        start_idx = 0
        for i, note in enumerate(session.performance_notes):
            if note.start_time >= start_time:
                start_idx = i
                break
        else:
            # If no note found, use the last note
            start_idx = len(session.performance_notes) - 1

        # Find the last note that ends at or before end_time
        end_idx = len(session.performance_notes) - 1
        for i in range(len(session.performance_notes) - 1, -1, -1):
            note = session.performance_notes[i]
            if note.end_time <= end_time:
                end_idx = i
                break

        if start_idx >= end_idx:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid time range: start_time {start_time} >= end_time {end_time} or no notes found in range",
            )

        # Load reference notes
        from .load_midi import load_midi_notes
        reference_notes = load_midi_notes(ref_data["filename"])

        # Run DTW alignment
        from .session_analysis import refine_match
        cost, refined_start_idx, refined_end_idx, path = refine_match(
            reference_notes=reference_notes,
            performance_notes=session.performance_notes,
            start_idx=start_idx,
            end_idx=end_idx,
        )

        if cost == float('inf') or refined_start_idx == -1 or refined_end_idx == -1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to create alignment for the span. The time range may not match the reference piece.",
            )

        # Create Performance object
        from .performance import Performance
        performance = Performance(
            ref_id=ref_id,
            session_id=session_id,
            start_idx=refined_start_idx,
            end_idx=refined_end_idx,
            perf_notes=session.performance_notes[refined_start_idx : refined_end_idx + 1],
            reference_notes=reference_notes,
        )
        performance.alignment_score = cost
        # Adjust path to subtract the start_idx from the performance indices
        adjusted_path = [
            (p[0], p[1] - refined_start_idx if p[1] != -1 else -1)
            for p in path
        ]
        performance.alignment_path = adjusted_path

        # Process DTW results
        performance.process_dtw_results()

        # Get reference title
        ref_title = ref_data.get("title", f"Reference {ref_id}")

        performance_notes_serialized = serialize_notes(performance.performance_notes)
        reference_notes_serialized = serialize_notes(performance.reference_notes)

        # Build analysis results
        analysis_results = {
            "dtw_cost": float(performance.alignment_score) if performance.alignment_score else 0.0,
            "avg_tempo_ratio": 1.0,  # TODO: Calculate from performance data
            "matched_count": sum(
                1 for n in performance.reference_notes
                if getattr(n, "match_type", None) == "matched"
            ),
            "missed_count": sum(
                1 for n in performance.reference_notes
                if getattr(n, "match_type", None) == "missed"
            ),
            "additional_count": sum(
                1 for n in performance.performance_notes
                if getattr(n, "match_type", None) == "additional"
            ),
            "notes": performance_notes_serialized,
            "reference_notes": reference_notes_serialized,
        }

        # Get actual start and end times
        start_time_actual = float(session.performance_notes[refined_start_idx].start_time)
        end_time_actual = float(session.performance_notes[refined_end_idx].end_time)

        # Create new span data with unique ID
        new_span = {
            "span_id": str(uuid.uuid4()),
            "ref_id": ref_id,
            "ref_title": ref_title,
            "start_note_index": refined_start_idx,
            "end_note_index": refined_end_idx,
            "start_time": start_time_actual,
            "end_time": end_time_actual,
            "analysis_results": analysis_results,
        }

        # Add to existing spans and update session
        existing_spans = existing_session.get("spans", [])
        existing_spans.append(new_span)

        # Update session in database
        success = update_session_spans(session_id, existing_spans, DB_PATH)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save new span to database",
            )

        return {
            "message": "Span added successfully",
            "span": new_span,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding span: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error adding span: {str(e)}",
        )


@app.put("/api/v1/sessions/{session_id}/spans")
async def update_session_spans_endpoint(
    session_id: int,
    spans: List[dict],
):
    """
    Update the spans data for a session.
    
    Args:
        session_id: Session ID
        spans: Updated list of span data with start_time and end_time
        
    Returns:
        Success message
    """
    try:
        # Get existing session to preserve other data
        existing_session = get_session_by_id(session_id, DB_PATH)
        if not existing_session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )

        # Update spans with new start_time and end_time values
        # Preserve all other span data (ref_id, ref_title, analysis_results, span_id, etc.)
        # Spans not in the updated list will be deleted
        # Log what the frontend sent
        logger.info(f"=== RECEIVED {len(spans)} spans from frontend ===")
        for i, s in enumerate(spans):
            logger.info(f"  Span {i}: start_time={s.get('start_time')}, end_time={s.get('end_time')}, span_id={s.get('span_id')}")
        
        updated_spans = []
        for updated_span in spans:
            # Find matching span in existing session
            # First try to match by span_id (most reliable), then fall back to ref_id + start_note_index
            matching_span = None
            updated_span_id = updated_span.get("span_id")
            start_note_index = updated_span.get("start_note_index")
            if updated_span_id:
                # Try to match by span_id first (most reliable)
                for existing_span in existing_session.get("spans", []):
                    if existing_span.get("span_id") == updated_span_id:
                        matching_span = existing_span
                        logger.info("Matching span found by span_id")
                        break
            
            if not matching_span and start_note_index is not None:
                # Fall back to matching by ref_id and start_note_index (for backward compatibility)
                for existing_span in existing_session.get("spans", []):
                    logger.info(f"Existing span by ref_id and start_note_index")
                    if (
                        existing_span.get("ref_id") == updated_span.get("ref_id")
                        and existing_span.get("start_note_index") == start_note_index
                    ):
                        matching_span = existing_span
                        logger.info(f"Matching span found")
                        break

            if matching_span:
                # Update start_time and end_time, preserve everything else (including span_id)
                updated_span_data = matching_span.copy()
                new_start_time = updated_span.get("start_time")
                new_end_time = updated_span.get("end_time")
                
                # Log what the request sent vs what's in the existing span
                logger.info(f"REQUEST times: start={new_start_time}, end={new_end_time}")
                logger.info(f"EXISTING times: start={matching_span.get('start_time')}, end={matching_span.get('end_time')}")
                
                # Check if times have changed - if so, re-run DTW alignment
                old_start_time = matching_span.get("start_time", 0.0)
                old_end_time = matching_span.get("end_time", 0.0)
                times_changed = (
                    abs(new_start_time - old_start_time) > 0.01 or 
                    abs(new_end_time - old_end_time) > 0.01
                )
                
                if times_changed:
                    logger.info("Times changed, re-running DTW alignment")
                    # Load session and run DTW alignment
                    session_file_path = existing_session["filename"]
                    
                    # Handle relative paths
                    if not os.path.isabs(session_file_path) and not os.path.exists(session_file_path):
                        performance_dir_path = os.path.join("data", "performance", os.path.basename(session_file_path))
                        if os.path.exists(performance_dir_path):
                            session_file_path = performance_dir_path
                    
                    session = Session(
                        performance_file_path=session_file_path,
                        session_id=session_id,
                        skip_auto_save=True,
                    )
                    
                    # Find note indices from new times
                    start_idx = 0
                    for i, note in enumerate(session.performance_notes):
                        if note.start_time >= new_start_time:
                            start_idx = i
                            break
                    else:
                        start_idx = len(session.performance_notes) - 1
                    
                    end_idx = len(session.performance_notes) - 1
                    for i in range(len(session.performance_notes) - 1, -1, -1):
                        note = session.performance_notes[i]
                        if note.end_time <= new_end_time:
                            end_idx = i
                            break
                    
                    # Get reference data and notes
                    ref_id = updated_span_data.get("ref_id")
                    reference_library = get_all_references(DB_PATH)
                    ref_data = next((r for r in reference_library if r["id"] == ref_id), None)
                    
                    if ref_data and start_idx < end_idx:
                        from .load_midi import load_midi_notes
                        from .session_analysis import refine_match
                        from .performance import Performance
                        
                        reference_notes = load_midi_notes(ref_data["filename"])
                        
                        # Run DTW alignment
                        cost, refined_start_idx, refined_end_idx, path = refine_match(
                            reference_notes=reference_notes,
                            performance_notes=session.performance_notes,
                            start_idx=start_idx,
                            end_idx=end_idx,
                        )
                        
                        if cost != float('inf') and refined_start_idx != -1 and refined_end_idx != -1:
                            # Create Performance object to process DTW results
                            performance = Performance(
                                ref_id=ref_id,
                                session_id=session_id,
                                start_idx=refined_start_idx,
                                end_idx=refined_end_idx,
                                perf_notes=session.performance_notes[refined_start_idx : refined_end_idx + 1],
                                reference_notes=reference_notes,
                            )
                            performance.alignment_score = cost
                            
                            # Adjust path to subtract the start_idx from the performance indices
                            adjusted_path = [
                                (p[0], p[1] - refined_start_idx if p[1] != -1 else -1)
                                for p in path
                            ]
                            performance.alignment_path = adjusted_path
                            performance.process_dtw_results()
                            
                            # Serialize notes with DTW analysis
                            performance_notes_serialized = serialize_notes(performance.performance_notes)
                            reference_notes_serialized = serialize_notes(performance.reference_notes)
                            
                            # Update analysis results
                            analysis_results = {
                                "dtw_cost": float(performance.alignment_score) if performance.alignment_score else 0.0,
                                "avg_tempo_ratio": 1.0,
                                "matched_count": sum(
                                    1 for n in performance.reference_notes
                                    if getattr(n, "match_type", None) == "matched"
                                ),
                                "missed_count": sum(
                                    1 for n in performance.reference_notes
                                    if getattr(n, "match_type", None) == "missed"
                                ),
                                "additional_count": sum(
                                    1 for n in performance.performance_notes
                                    if getattr(n, "match_type", None) == "additional"
                                ),
                                "notes": performance_notes_serialized,
                                "reference_notes": reference_notes_serialized,
                            }
                            
                            # Update span with refined alignment
                            updated_span_data["start_note_index"] = refined_start_idx
                            updated_span_data["end_note_index"] = refined_end_idx
                            updated_span_data["start_time"] = float(session.performance_notes[refined_start_idx].start_time)
                            updated_span_data["end_time"] = float(session.performance_notes[refined_end_idx].end_time)
                            updated_span_data["analysis_results"] = analysis_results
                            logger.info(f"DTW alignment complete: indices {refined_start_idx}-{refined_end_idx}")
                        else:
                            logger.warning("DTW alignment failed, keeping original times")
                            updated_span_data["start_time"] = new_start_time if new_start_time is not None else old_start_time
                            updated_span_data["end_time"] = new_end_time if new_end_time is not None else old_end_time
                    else:
                        logger.warning("Invalid span or reference not found, keeping original times")
                        updated_span_data["start_time"] = new_start_time if new_start_time is not None else old_start_time
                        updated_span_data["end_time"] = new_end_time if new_end_time is not None else old_end_time
                else:
                    # Times haven't changed, just preserve existing data
                    updated_span_data["start_time"] = new_start_time if new_start_time is not None else old_start_time
                    updated_span_data["end_time"] = new_end_time if new_end_time is not None else old_end_time
                
                # Ensure span_id is preserved
                ensure_span_id(updated_span_data)
                updated_spans.append(updated_span_data)
            else:
                logger.info(f"No matching span found, trying to find by ref_id and time range")
                # If no match found, this might be a newly created span that was just aligned
                # Try to find by ref_id and time range (for spans that were just created)
                matching_span_by_time = None
                for existing_span in existing_session.get("spans", []):
                    if (
                        existing_span.get("ref_id") == updated_span.get("ref_id")
                        and abs(existing_span.get("start_time", 0) - updated_span.get("start_time", 0)) < 0.1
                        and abs(existing_span.get("end_time", 0) - updated_span.get("end_time", 0)) < 0.1
                    ):
                        matching_span_by_time = existing_span
                        logger.info(f"Matching span by time: {matching_span_by_time}")
                        break
                
                if matching_span_by_time:
                    # Update the newly created span
                    updated_span_data = matching_span_by_time.copy()
                    new_start_time = updated_span.get("start_time")
                    new_end_time = updated_span.get("end_time")
                    updated_span_data["start_time"] = new_start_time if new_start_time is not None else matching_span_by_time.get("start_time", 0.0)
                    updated_span_data["end_time"] = new_end_time if new_end_time is not None else matching_span_by_time.get("end_time", 0.0)
                    logger.info(f"Updated span data: {updated_span_data}")
                    # Ensure span_id is preserved
                    updated_spans.append(updated_span_data)
                else:
                    # If still no match, this is an error - span should have been created first
                    logger.warning(f"No matching span found for ref_id {updated_span.get('ref_id')}, start_time {updated_span.get('start_time')}")
                    # Skip this span - it will be deleted

        
        # Update in database
        success = update_session_spans(session_id, updated_spans, DB_PATH)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update session spans",
            )

        return {
            "message": "Session spans updated successfully",
            "session_id": session_id,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating session spans: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error updating session spans: {str(e)}",
        )


def _normalized_time_fields(note: dict):
    """Extract start/end times with sensible fallbacks from Note or dict."""
    if isinstance(note, Note):
        return float(note.start_time), float(note.end_time)

    start_time = note.get("start_time", note.get("time_start", 0.0))
    end_time = note.get("end_time", note.get("time_end"))
    duration = note.get("duration")
    if end_time is None and duration is not None:
        end_time = float(start_time) + float(duration)
    if end_time is None:
        end_time = start_time
    return float(start_time), float(end_time)


def _dict_to_note(note_dict: dict) -> Note:
    """Convert a stored note dictionary into a Note instance with defaults."""
    start_time, end_time = _normalized_time_fields(note_dict)
    return Note(
        pitch=int(note_dict.get("pitch", 0)),
        start_time=start_time,
        end_time=end_time,
        velocity=int(note_dict.get("velocity", 0) or 0),
        previous_time_offset=float(note_dict.get("previous_time_offset", 0.0) or 0.0),
        next_time_offset=float(note_dict.get("next_time_offset", 0.0) or 0.0),
        duration=float(note_dict.get("duration", end_time - start_time)),
        match_type=str(note_dict.get("match_type", "unaligned")),
        error_category=str(note_dict.get("error_category", "0")),
        signed_timing_error=float(note_dict.get("signed_timing_error", 0.0) or 0.0),
        pitch_mismatch_error=int(note_dict.get("pitch_mismatch_error", 0) or 0),
        duration_error=float(note_dict.get("duration_error", 0.0) or 0.0),
        dynamic_jerkiness=float(note_dict.get("dynamic_jerkiness", 0.0) or 0.0),
        timing_error_category=str(note_dict.get("timing_error_category", "0")),
        pitch_error_category=str(note_dict.get("pitch_error_category", "0")),
        duration_error_category=str(note_dict.get("duration_error_category", "0")),
        dynamic_jerkiness_category=str(note_dict.get("dynamic_jerkiness_category", "0")),
        error_cost=float(note_dict.get("error_cost", 0.0) or 0.0),
        ref_note_index=int(note_dict.get("ref_note_index", -1) or -1),
        mapped_start_time=float(note_dict.get("mapped_start_time", start_time) or start_time),
    )


def _coerce_notes(notes: list) -> List[Note]:
    """Ensure a list of dictionaries is converted into Note instances."""
    if not notes:
        return []
    converted: List[Note] = []
    for n in notes:
        if isinstance(n, Note):
            converted.append(n)
        elif isinstance(n, dict):
            converted.append(_dict_to_note(n))
    return converted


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
    logger.info(performance_notes[-1])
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


def _build_visualization_response(span: dict, visualization_type: VisualizationType) -> VisualizationResponse:
    """Dispatch to visualization strategy based on the requested type."""
    strategies = {
        VisualizationType.TIMING: _build_timing_viz,
        VisualizationType.DYNAMICS: _build_dynamics_viz,
        VisualizationType.PITCH: _build_pitch_viz,
        VisualizationType.DURATION: _build_duration_viz,
    }

    strategy = strategies.get(visualization_type)
    if not strategy:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown visualization type: {visualization_type}",
        )

    return strategy(span)


@app.get(
    "/api/sessions/{session_id}/performances/{performance_id}/visualization",
    response_model=VisualizationResponse,
)
async def get_performance_visualization(
    session_id: int,
    performance_id: int,
    viz_type: VisualizationType = Query(
        default=VisualizationType.TIMING, alias="type"
    ),
):
    """
    Return a backend-owned visualization view model for a specific performance.

    Args:
        session_id: Session identifier.
        performance_id: Index of the performance/span within the session.
        viz_type: Visualization type (timing, dynamics, pitch).
    """
    try:
        session = get_session_by_id(session_id, DB_PATH)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )

        spans = session.get("spans") or []
        if performance_id < 0 or performance_id >= len(spans):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Performance {performance_id} not found for session {session_id}",
            )

        span = spans[performance_id]
        visualization = _build_visualization_response(span, viz_type)
        return visualization
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Error building visualization for session %s performance %s: %s",
            session_id,
            performance_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to build visualization",
        ) from exc


@app.post("/api/v1/sessions")
async def upload_and_analyze_session(file: UploadFile = File(...)):
    """
    Upload a MIDI file and run full analysis pipeline.

    Args:
        file: Uploaded MIDI file

    Returns:
        Session ID and basic info
    """
    # Validate file type
    if not file.filename.endswith((".mid", ".midi")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be a MIDI file (.mid or .midi)",
        )

    temp_file_path = None

    try:
        # Check for existing session by original filename BEFORE processing
        logger.info(f"Checking for existing session with filename: {file.filename}")
        existing_session = get_session_by_filename(file.filename, DB_PATH)
        existing_session_id = existing_session["id"] if existing_session else None

        # Save uploaded file to permanent location in data/performance/
        performance_dir = Path("data/performance")
        performance_dir.mkdir(parents=True, exist_ok=True)
        
        # Check if file already exists - if so, reuse it instead of saving duplicate
        saved_file_path = performance_dir / file.filename
        
        if saved_file_path.exists():
            logger.info(f"File already exists at {saved_file_path}, reusing existing file")
        else:
            # Save the file only if it doesn't exist
            with open(saved_file_path, "wb") as saved_file:
                shutil.copyfileobj(file.file, saved_file)
            logger.info(f"Uploaded file saved to: {saved_file_path}")
        
        temp_file_path = str(saved_file_path)

        # Load reference library
        reference_library = get_all_references(DB_PATH)
        if not reference_library:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No references found in database. Please add references first.",
            )

        # Create Session - skip auto-save in constructor since we'll save with original filename after analysis
        logger.info("Creating session...")
        session = Session(performance_file_path=temp_file_path, session_id=existing_session_id, skip_auto_save=True)

        if not session.performance_notes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to load notes from MIDI file",
            )

        # Run full pipeline
        logger.info("Running full analysis pipeline...")
        session.scan_and_identify(reference_library)
        session.create_performances(reference_library)
        session.process_all_results()

        # Save to database using the saved file path
        # If existing session, this will update it; otherwise create new
        logger.info("Saving session to database...")
        session_id = session.save_to_db(DB_PATH, original_filename=temp_file_path)

        if not session_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save session to database",
            )

        # Return response
        return {
            "id": session_id,
            "session_id": session_id,
            "filename": file.filename,
            "duration": session.duration,
            "spans_count": len(session.detected_spans),
            "message": "Session analyzed and saved successfully" if not existing_session_id else "Session analyzed and updated successfully",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing session: {e}")
        import traceback

        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error processing session: {str(e)}",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing session: {e}")
        import traceback

        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error processing session: {str(e)}",
        )


@app.get("/api/v1/references")
async def get_references():
    """
    Get all references from the reference library.
    """
    try:
        references = get_all_references(DB_PATH)
        return references
    except Exception as e:
        logger.error(f"Error retrieving references: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving references: {str(e)}",
        )


@app.get("/api/v1/references/{reference_id}")
async def get_reference(reference_id: int):
    """
    Get a single reference by ID with notes for piano roll visualization.
    
    Args:
        reference_id: Reference ID
        
    Returns:
        Reference data including notes array for piano roll
    """
    try:
        references = get_all_references(DB_PATH)
        ref = next((r for r in references if r["id"] == reference_id), None)
        
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        
        # Load reference notes for piano roll
        from .load_midi import load_midi_notes
        try:
            notes = load_midi_notes(ref["filename"])
            # Format notes for PianoRollChart component
            # Reference notes are un-annotated, so status is 'correct' and no error_category
            ref["notes"] = [
                {
                    "time_start": float(n.start_time),
                    "time_end": float(n.end_time),
                    "pitch": n.pitch,
                    "status": "correct",
                    "error_category": None,
                }
                for n in notes
            ]
        except Exception as e:
            logger.warning(f"Could not load notes for reference {reference_id}: {e}")
            ref["notes"] = []
        
        return ref
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving reference {reference_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving reference: {str(e)}",
        )


@app.get("/api/v1/references/{reference_id}/history")
async def get_reference_history(reference_id: int):
    """
    Get historical practice data for a reference piece.
    
    Returns all practice sessions that contain spans matching this reference,
    with alignment scores over time.
    
    Args:
        reference_id: Reference ID
        
    Returns:
        List of historical data points with date and alignment_score
    """
    try:
        # Verify reference exists
        references = get_all_references(DB_PATH)
        ref = next((r for r in references if r["id"] == reference_id), None)
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        
        # Get reference note count for normalization
        ref_note_count = ref.get("note_count", 0)
        if ref_note_count == 0:
            # Try to load notes to get count
            try:
                from .load_midi import load_midi_notes
                notes = load_midi_notes(ref["filename"])
                ref_note_count = len(notes)
            except Exception:
                ref_note_count = 100  # Default fallback
        
        # Get all sessions
        all_sessions = get_all_sessions(DB_PATH)
        historical_data = []
        
        for session_summary in all_sessions:
            raw_id = session_summary.get("id")
            try:
                session_id = int(raw_id)
            except (TypeError, ValueError):
                logger.warning(f"Skipping session with invalid id: {raw_id}")
                continue

            session_detail = get_session_by_id(session_id, DB_PATH)
            
            if not session_detail or not session_detail.get("spans"):
                continue
            
            # Find spans matching this reference
            for span_index, span in enumerate(session_detail["spans"]):
                if span.get("ref_id") == reference_id:
                    dtw_cost = span.get("analysis_results", {}).get("dtw_cost", 0)
                    
                    alignment_score = dtw_cost
                    
                    # Extract date from timestamp
                    timestamp = session_detail.get("timestamp", "")
                    date = timestamp.split("T")[0] if "T" in timestamp else timestamp[:10]
                    
                    # Get span_id for tracking/updates
                    span_id = span.get("span_id")
                    if not span_id:
                        # Generate ID for spans that don't have one (backward compatibility)
                        span_id = str(uuid.uuid4())
                    
                    historical_data.append({
                        "span_id": span_id,
                        "span_index": span_index,
                        "date": date,
                        "alignment_score": round(alignment_score, 1),
                        "session_id": session_id,
                    })
        
        # Sort by date (oldest first)
        historical_data.sort(key=lambda x: x["date"])
        
        return historical_data
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving reference history for {reference_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving reference history: {str(e)}",
        )


@app.post("/api/v1/references")
async def add_reference(
    file: UploadFile = File(...),
    title: Optional[str] = None,
    composer: Optional[str] = None,
    performer: Optional[str] = None,
):
    """
    Add a new reference MIDI file to the library.

    Args:
        file: Uploaded MIDI file
        title: Optional title for the reference
        composer: Optional composer name
        performer: Optional performer name
    """
    # Validate file type
    if not file.filename.endswith((".mid", ".midi")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be a MIDI file (.mid or .midi)",
        )

    # Create temporary file for upload
    temp_file_path = None

    try:
        # Save uploaded file to temporary location
        suffix = Path(file.filename).suffix
        with tempfile.NamedTemporaryFile(
            delete=False, suffix=suffix
        ) as temp_file:
            shutil.copyfileobj(file.file, temp_file)
            temp_file_path = temp_file.name

        # Use filename as title if not provided
        if not title:
            title = os.path.basename(file.filename)
            if title.endswith(".mid") or title.endswith(".midi"):
                title = title[:-4]

        # Add reference to database
        ref_id = add_reference_midi(
            filepath=temp_file_path,
            title=title or "Unknown",
            composer=composer or "Unknown",
            performer=performer or "Unknown",
            db_path=DB_PATH,
        )

        if not ref_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to add reference to database",
            )

        return {
            "id": ref_id,
            "title": title,
            "composer": composer,
            "performer": performer,
            "filename": file.filename,
            "message": "Reference added successfully",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding reference: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error adding reference: {str(e)}",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing session: {e}")
        import traceback

        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error processing session: {str(e)}",
        )


@app.post("/api/v1/references/scan-directory")
async def scan_directory_endpoint(request: DirectoryScanRequest):
    """
    Scan a directory for MIDI files and add them to the reference library.
    
    Args:
        request: Request body containing directory_path
        
    Returns:
        List of added references
    """
    try:
        directory_path = request.directory_path
        # Validate directory exists
        if not os.path.isdir(directory_path):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Directory does not exist: {directory_path}",
            )

        # Scan directory for MIDI files
        midi_files = scan_directory_for_references(directory_path)
        
        if not midi_files:
            return {
                "message": "No MIDI files found in directory",
                "added_count": 0,
                "references": [],
            }

        # Add each file to the database
        added_references = []
        for filepath in midi_files:
            try:
                # Extract title from filename
                title = os.path.basename(filepath)
                if title.endswith((".mid", ".midi")):
                    title = title[:-4]
                
                ref_id = add_reference_midi(
                    filepath=filepath,
                    title=title or "Unknown",
                    composer="Unknown",
                    performer="Unknown",
                    db_path=DB_PATH,
                )
                
                if ref_id:
                    added_references.append({
                        "id": ref_id,
                        "title": title,
                        "filename": filepath,
                    })
            except Exception as e:
                logger.warning(f"Failed to add reference from {filepath}: {e}")
                continue

        return {
            "message": f"Successfully added {len(added_references)} references",
            "added_count": len(added_references),
            "references": added_references,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning directory: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error scanning directory: {str(e)}",
        )


@app.put("/api/v1/references/{reference_id}")
async def update_reference_endpoint(
    reference_id: int,
    title: Optional[str] = None,
    composer: Optional[str] = None,
    performer: Optional[str] = None,
):
    """
    Update metadata for a reference.
    
    Args:
        reference_id: Reference ID
        title: Optional new title
        composer: Optional new composer
        performer: Optional new performer
        
    Returns:
        Success message
    """
    try:
        success = update_reference(
            reference_id=reference_id,
            title=title,
            composer=composer,
            performer=performer,
            db_path=DB_PATH,
        )
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )

        return {
            "message": "Reference updated successfully",
            "reference_id": reference_id,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating reference: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error updating reference: {str(e)}",
        )


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}

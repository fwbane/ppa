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
    get_session_span_by_index,
    get_session_by_filename,
    get_note_statistics,
    get_reference_statistics,
    get_aggregate_note_statistics,
    init_db,
    update_reference,
    update_session_spans,
)
from .library_manager import scan_directory_for_references
from .session import Session
from .note import serialize_notes
from .visualization import (
    _build_timing_viz, 
    _build_dynamics_viz, 
    _build_duration_viz, 
    _build_pitch_viz, 
    _build_evenness_viz,
    _build_velocity_viz,
    _build_cluster_viz,
    _build_reference_viz,
    _note_to_view_model,
    VisualizationType, 
    VisualizationResponse, 
    COLORS
)
from .dtw import get_refined_threshold

logger = get_logger(__name__)


def _resolve_session_file_path(session_filename: str) -> str:
    """
    Resolve session file path with fallback logic.
    
    Args:
        session_filename: Filename from database (may be absolute or relative)
        
    Returns:
        Resolved absolute path
        
    Raises:
        HTTPException if file not found
    """
    if os.path.isabs(session_filename) and os.path.exists(session_filename):
        return session_filename
    
    if os.path.exists(session_filename):
        return session_filename
    
    # Try data/performance/ directory
    performance_dir_path = os.path.join("data", "performance", os.path.basename(session_filename))
    if os.path.exists(performance_dir_path):
        return performance_dir_path
    
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Session file not found: {session_filename}. Please re-upload the session file.",
    )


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


@app.get("/api/v1/sessions/{session_id}/notes")
async def get_session_notes_endpoint(
    session_id: int,
    start_time: Optional[float] = Query(default=None),
    end_time: Optional[float] = Query(default=None),
    padding: float = Query(default=0.5),
):
    """
    Get performance notes for a session (windowed). Now uses database cache for fast retrieval.
    
    Args:
        session_id: Session ID
        start_time: Optional start time in seconds (includes padding)
        end_time: Optional end time in seconds (includes padding)
        padding: Time padding in seconds (default 0.5s)
        
    Returns:
        List of minimal note dicts for piano roll rendering
    """
    try:
        from .db_manager import get_session_notes
        
        # Try to get notes from database cache (fast!)
        notes = get_session_notes(session_id, start_time, end_time, padding, DB_PATH)
        
        # If no notes in cache, fall back to MIDI file parsing (for old data)
        if not notes:
            logger.warning(f"No cached notes for session {session_id}, falling back to MIDI file parsing")
            session_data = get_session_by_id(session_id, DB_PATH)
            if not session_data:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Session {session_id} not found",
                )
            
            session_file_path = _resolve_session_file_path(session_data["filename"])
            
            from .load_midi import load_midi_notes
            midi_notes = load_midi_notes(session_file_path)
            
            # Filter by time window if provided
            if start_time is not None and end_time is not None:
                s = start_time - padding
                e = end_time + padding
                midi_notes = [
                    n for n in midi_notes
                    if (n.start_time >= s and n.start_time <= e) or
                       (n.end_time >= s and n.end_time <= e) or
                       (n.start_time <= s and n.end_time >= e)
                ]
            
            # Convert to dict format
            notes = [
                {
                    "pitch": int(n.pitch),
                    "start_time": float(n.start_time),
                    "end_time": float(n.end_time),
                    "velocity": int(n.velocity),
                }
                for n in midi_notes
            ]
        
        return notes
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving session notes: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving session notes: {str(e)}",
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
        session_file_path = _resolve_session_file_path(existing_session["filename"])
        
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
        #threshold = get_refined_threshold(ref_data['filename'])
        threshold = 99999.0  # Disable thresholding for span addition
        

        # Run DTW alignment
        from .session_analysis import refine_match
        cost, refined_start_idx, refined_end_idx, path = refine_match(
            reference_notes=reference_notes,
            performance_notes=session.performance_notes,
            start_idx=start_idx,
            end_idx=end_idx,
            threshold_value=threshold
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

        num_notes = len(performance.performance_notes)
        dtw_cost = float(performance.alignment_score) if performance.alignment_score else 0.0
        normalized_dtw_cost = dtw_cost / num_notes if num_notes > 0 else 0.0

        # Build analysis results
        analysis_results = {
            "dtw_cost": dtw_cost,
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
            "num_notes": num_notes,
            "normalized_dtw_cost": normalized_dtw_cost,
            "num_right_notes": performance.num_right_notes,
            "percent_right_notes": performance.percent_right_notes,
            "num_wrong_notes": performance.num_wrong_notes,
            "num_extra_notes": performance.num_extra_notes,
            "num_missed_notes": performance.num_missed_notes,
            "notes_per_second": performance.notes_per_second,
            "avg_absolute_duration_error": performance.avg_absolute_duration_error,
            "avg_absolute_tempo_evenness": performance.avg_absolute_tempo_evenness,
            "avg_absolute_dynamic_jerkiness": performance.avg_absolute_dynamic_jerkiness,
            "togetherness_score": performance.togetherness_score,
            "average_onset_error": performance.average_onset_error,
            "timing_stats": performance.timing_stats,
            "dynamics_stats": performance.dynamics_stats,
            "evenness_stats": performance.evenness_stats,
            "velocity_stats": performance.velocity_stats,
            "duration_stats": performance.duration_stats,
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
                        threshold = get_refined_threshold(ref_data['filename'])
                        
                        # Run DTW alignment
                        cost, refined_start_idx, refined_end_idx, path = refine_match(
                            reference_notes=reference_notes,
                            performance_notes=session.performance_notes,
                            start_idx=start_idx,
                            end_idx=end_idx,
                            threshold_value=threshold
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
                            
                            num_notes = len(performance.performance_notes)
                            dtw_cost = float(performance.alignment_score) if performance.alignment_score else 0.0
                            normalized_dtw_cost = dtw_cost / num_notes if num_notes > 0 else 0.0

                            # Update analysis results
                            analysis_results = {
                                "dtw_cost": dtw_cost,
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
                                "num_notes": num_notes,
                                "normalized_dtw_cost": normalized_dtw_cost,
                                "num_right_notes": performance.num_right_notes,
                                "percent_right_notes": performance.percent_right_notes,
                                "num_wrong_notes": performance.num_wrong_notes,
                                "num_extra_notes": performance.num_extra_notes,
                                "num_missed_notes": performance.num_missed_notes,
                                "notes_per_second": performance.notes_per_second,
                                "avg_absolute_duration_error": performance.avg_absolute_duration_error,
                                "avg_absolute_tempo_evenness": performance.avg_absolute_tempo_evenness,
                                "avg_absolute_dynamic_jerkiness": performance.avg_absolute_dynamic_jerkiness,
                                "togetherness_score": performance.togetherness_score,
                                "average_onset_error": performance.average_onset_error,
                                "timing_stats": performance.timing_stats,
                                "dynamics_stats": performance.dynamics_stats,
                                "evenness_stats": performance.evenness_stats,
                                "velocity_stats": performance.velocity_stats,
                                "duration_stats": performance.duration_stats,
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


def _build_visualization_response(span: dict, visualization_type: VisualizationType) -> VisualizationResponse:
    """Dispatch to visualization strategy based on the requested type."""
    strategies = {
        VisualizationType.TIMING: _build_timing_viz,
        VisualizationType.DYNAMICS: _build_dynamics_viz,
        VisualizationType.PITCH: _build_pitch_viz,
        VisualizationType.DURATION: _build_duration_viz,
        VisualizationType.EVENNESS: _build_evenness_viz,
        VisualizationType.VELOCITY: _build_velocity_viz,
        VisualizationType.CLUSTER: _build_cluster_viz
    }

    strategy = strategies.get(visualization_type)
    if not strategy:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown visualization type: {visualization_type}",
        )

    return strategy(span)


def _build_reference_visualization(reference_id: int, visualization_type: VisualizationType) -> VisualizationResponse:
    """
    Build a backend-owned visualization for a reference piece aggregated across
    all performances.
    
    This function handles data fetching and delegates to _build_reference_viz
    for visualization construction. Now uses database cache for fast access!
    """
    ref = get_reference_by_id(reference_id, DB_PATH)
    if not ref:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reference {reference_id} not found",
        )

    try:
        # Try to get reference notes from database cache (fast!)
        from .db_manager import get_reference_notes
        cached_ref_notes = get_reference_notes(reference_id, DB_PATH)
        
        if cached_ref_notes:
            # Convert cached dict notes to Note objects for compatibility
            from .note import Note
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
            logger.debug(f"Using cached reference notes for ref_id {reference_id}")
        else:
            # Fall back to MIDI file parsing (for old data)
            logger.warning(f"No cached reference notes for ref_id {reference_id}, falling back to MIDI parsing")
            from .load_midi import load_midi_notes
            reference_notes = load_midi_notes(ref["filename"])
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Failed to load reference MIDI for visualization: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load reference MIDI for visualization",
        ) from exc

    # Fetch aggregated stats from database
    aggregates = get_aggregate_note_statistics(reference_id, DB_PATH) or []

    # Delegate to visualization module for construction
    return _build_reference_viz(reference_notes, aggregates, visualization_type)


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
        span = get_session_span_by_index(session_id, performance_id, DB_PATH)
        if not span:
            # Distinguish missing session from out-of-range performance index.
            session = get_session_by_id(session_id, DB_PATH)
            if not session:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Session {session_id} not found",
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Performance {performance_id} not found for session {session_id}",
            )
        
        # Load reference notes dynamically if not present
        # Now uses database cache for fast access!
        analysis_results = span.get("analysis_results") or {}
        if not analysis_results.get("reference_notes"):
            ref_id = span.get("ref_id")
            if ref_id:
                # Try to get reference notes from database cache (fast!)
                from .db_manager import get_reference_notes
                cached_ref_notes = get_reference_notes(ref_id, DB_PATH)
                
                if cached_ref_notes:
                    # Use cached notes
                    reference_notes = cached_ref_notes
                    logger.debug(f"Using cached reference notes for ref_id {ref_id}")
                else:
                    # Fall back to MIDI file parsing (for old data)
                    logger.warning(f"No cached reference notes for ref_id {ref_id}, falling back to MIDI parsing")
                    ref_data = get_reference_by_id(ref_id, DB_PATH)
                    if ref_data and ref_data.get("filename"):
                        try:
                            from .load_midi import load_midi_notes
                            midi_notes = load_midi_notes(ref_data["filename"])
                            reference_notes = [
                                {
                                    "pitch": int(n.pitch),
                                    "start_time": float(n.start_time),
                                    "end_time": float(n.end_time),
                                    "velocity": int(n.velocity),
                                    "duration": float(n.end_time - n.start_time),
                                }
                                for n in midi_notes
                            ]
                        except Exception as e:
                            logger.warning(f"Could not load reference MIDI for ref_id {ref_id}: {e}")
                            reference_notes = []
                    else:
                        reference_notes = []
                
                # Serialize reference notes for visualization
                analysis_results["reference_notes"] = [
                    {
                        "pitch": int(n.get("pitch", 0)),
                        "start_time": float(n.get("start_time", 0.0)),
                        "end_time": float(n.get("end_time", 0.0)),
                        "velocity": int(n.get("velocity", 0)),
                        "duration": float(n.get("end_time", 0.0) - n.get("start_time", 0.0)),
                        "match_type": "unaligned",  # Will be updated based on performance notes
                    }
                    for n in reference_notes
                ]
                
                # Mark reference notes as matched/missed based on performance notes
                perf_notes = analysis_results.get("notes") or []
                matched_ref_indices = set()
                for pn in perf_notes:
                    ref_idx = pn.get("ref_note_index", -1)
                    if ref_idx >= 0 and pn.get("match_type") == "matched":
                        matched_ref_indices.add(ref_idx)
                
                for idx, ref_note in enumerate(analysis_results["reference_notes"]):
                    if idx in matched_ref_indices:
                        ref_note["match_type"] = "matched"
                    else:
                        ref_note["match_type"] = "missed"
                
                span["analysis_results"] = analysis_results
        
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
async def get_references(include_stats: bool = Query(default=False)):
    """
    Get all references from the reference library.
    
    Args:
        include_stats: If True, includes aggregated practice statistics for each reference
    """
    try:
        references = get_all_references(DB_PATH)
        
        if include_stats:
            # Fetch statistics for each reference and merge with reference data
            for ref in references:
                ref_id = ref.get("id")
                if ref_id is not None:
                    stats = get_reference_statistics(ref_id, DB_PATH)
                    if stats:
                        # Add stats fields to reference object
                        ref["avg_accuracy"] = stats.get("avg_accuracy", None)
                        ref["avg_notes_per_second"] = stats.get("avg_notes_per_second", None)
                        ref["avg_normalized_dtw_cost"] = stats.get("avg_normalized_dtw_cost", None)
                        ref["avg_timing_error"] = stats.get("avg_onset_error", None)  # Use onset_error as timing error
                        ref["avg_togetherness_score"] = stats.get("avg_togetherness_score", None)
                        ref["total_practice_count"] = stats.get("total_spans", 0)
                    else:
                        # No practice data yet
                        ref["avg_accuracy"] = None
                        ref["avg_notes_per_second"] = None
                        ref["avg_normalized_dtw_cost"] = None
                        ref["avg_timing_error"] = None
                        ref["avg_togetherness_score"] = None
                        ref["total_practice_count"] = 0
        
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


@app.get(
    "/api/v1/references/{reference_id}/visualization",
    response_model=VisualizationResponse,
)
async def get_reference_visualization(
    reference_id: int,
    viz_type: VisualizationType = Query(default=VisualizationType.TIMING, alias="type"),
):
    """
    Build a visualization for a reference aggregated across all performances.
    """
    try:
        return _build_reference_visualization(reference_id, viz_type)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Error building reference visualization for %s: %s",
            reference_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to build reference visualization",
        ) from exc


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
                    analysis_results = span.get("analysis_results", {})
                    dtw_cost = analysis_results.get("dtw_cost", 0)
                    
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
                        "analysis_results": analysis_results,  # Include full analysis results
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


@app.get("/api/v1/references/{reference_id}/stats")
async def get_reference_stats_endpoint(reference_id: int):
    """
    Get aggregate statistics for a reference piece across all practice sessions.
    
    This endpoint leverages the normalized database schema to efficiently 
    compute statistics without loading JSON blobs.
    
    Args:
        reference_id: Reference ID
        
    Returns:
        Aggregate statistics including:
        - Total practice sessions and spans
        - Average timing/duration errors
        - Average DTW cost
        - Top 10 problematic notes (by error cost)
    """
    try:
        # Verify reference exists
        ref = get_reference_by_id(reference_id, DB_PATH)
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        
        stats = get_reference_statistics(reference_id, DB_PATH)
        
        if not stats:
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
        
        return stats
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting reference stats for {reference_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting reference statistics: {str(e)}",
        )


@app.get("/api/v1/references/{reference_id}/notes/{ref_note_index}/stats")
async def get_note_stats_endpoint(reference_id: int, ref_note_index: int):
    """
    Get aggregate statistics for a specific note in a reference piece.
    
    This is the key endpoint enabled by database normalization - it answers:
    "How do I efficiently get the average timing_error for note #339 in reference #27?"
    
    Args:
        reference_id: Reference ID
        ref_note_index: Note index within the reference (0-based)
        
    Returns:
        Aggregate statistics for this specific note:
        - Times played across all sessions
        - Average/min/max/std timing error
        - Average duration error
        - Average pitch mismatch
        - Match type distribution (matched/missed/additional counts)
    """
    try:
        # Verify reference exists
        ref = get_reference_by_id(reference_id, DB_PATH)
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        
        stats = get_note_statistics(reference_id, ref_note_index, DB_PATH)
        
        if not stats:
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
        
        return stats
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting note stats for ref {reference_id} note {ref_note_index}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting note statistics: {str(e)}",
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

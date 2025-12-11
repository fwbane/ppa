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

from fastapi import FastAPI, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware

from .common import get_logger
from .db_manager import (
    DB_PATH,
    add_reference_midi,
    get_all_references,
    get_all_sessions,
    get_session_by_id,
    get_session_by_filename,
    init_db,
    update_reference,
    update_session_spans,
)
from .library_manager import scan_directory_for_references
from .session import Session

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
async def get_session(session_id: str):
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
        session_id: Session ID (can be 'sess-123' format or just '123')
    """
    try:
        # Handle both 'sess-123' and '123' formats
        if session_id.startswith("sess-"):
            session_id_int = int(session_id.replace("sess-", ""))
        else:
            session_id_int = int(session_id)

        session_data = get_session_by_id(session_id_int, DB_PATH)

        if not session_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )

        # Return session data with full performance analysis
        # Format: { id, timestamp, filename, duration, spans: [{ ref_id, ref_title, ..., analysis_results: { notes: [...] } }] }
        return session_data
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid session ID format: {session_id}",
        )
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
    session_id: str,
    request: AddSpanRequest,
):
    """
    Add a new span to a session with DTW alignment.
    
    Args:
        session_id: Session ID (can be 'sess-123' format or just '123')
        ref_id: Reference ID
        start_time: Start time in seconds
        end_time: End time in seconds
        
    Returns:
        Success message with created span data
    """
    try:
        # Handle both 'sess-123' and '123' formats
        if session_id.startswith("sess-"):
            session_id_int = int(session_id.replace("sess-", ""))
        else:
            session_id_int = int(session_id)

        # Get existing session
        existing_session = get_session_by_id(session_id_int, DB_PATH)
        if not existing_session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )

        ref_id = request.ref_id
        start_time = request.start_time
        end_time = request.end_time

        # Get reference data
        reference_library = get_all_references(DB_PATH)
        ref_data = next((r for r in reference_library if r["id"] == ref_id), None)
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
            session_id=session_id_int,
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
            session_id=session_id_int,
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

        # Serialize performance notes
        performance_notes_serialized = [
            {
                "pitch": n.pitch,
                "start_time": float(n.start_time),
                "end_time": float(n.end_time),
                "velocity": n.velocity,
                "match_type": getattr(n, "match_type", "unaligned"),
                "error_category": getattr(n, "error_category", None),
                "signed_timing_error": float(getattr(n, "signed_timing_error", 0.0)),
                "error_cost": float(getattr(n, "error_cost", 0.0)),
                "ref_note_index": getattr(n, "ref_note_index", -1),
            }
            for n in performance.performance_notes
        ]

        # Serialize reference notes
        reference_notes_serialized = [
            {
                "pitch": n.pitch,
                "start_time": float(n.start_time),
                "end_time": float(n.end_time),
                "velocity": n.velocity,
                "match_type": getattr(n, "match_type", "unaligned"),
                "error_category": getattr(n, "error_category", None),
                "signed_timing_error": float(getattr(n, "signed_timing_error", 0.0)),
                "error_cost": float(getattr(n, "error_cost", 0.0)),
            }
            for n in performance.reference_notes
        ]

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
        success = update_session_spans(session_id_int, existing_spans, DB_PATH)
        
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
    session_id: str,
    spans: List[dict],
):
    """
    Update the spans data for a session.
    
    Args:
        session_id: Session ID (can be 'sess-123' format or just '123')
        spans: Updated list of span data with start_time and end_time
        
    Returns:
        Success message
    """
    try:
        # Handle both 'sess-123' and '123' formats #TODO: No, don't
        if session_id.startswith("sess-"):
            session_id_int = int(session_id.replace("sess-", ""))
        else:
            session_id_int = int(session_id)

        # Get existing session to preserve other data
        existing_session = get_session_by_id(session_id_int, DB_PATH)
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
                
                logger.info(f"Time change check: old=({old_start_time}, {old_end_time}), new=({new_start_time}, {new_end_time}), changed={times_changed}")
                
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
                        session_id=session_id_int,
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
                                session_id=session_id_int,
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
                            performance_notes_serialized = [
                                {
                                    "pitch": n.pitch,
                                    "start_time": float(n.start_time),
                                    "end_time": float(n.end_time),
                                    "velocity": n.velocity,
                                    "match_type": getattr(n, "match_type", "unaligned"),
                                    "error_category": getattr(n, "error_category", None),
                                    "signed_timing_error": float(getattr(n, "signed_timing_error", 0.0)),
                                    "error_cost": float(getattr(n, "error_cost", 0.0)),
                                    "ref_note_index": getattr(n, "ref_note_index", -1),
                                }
                                for n in performance.performance_notes
                            ]
                            
                            reference_notes_serialized = [
                                {
                                    "pitch": n.pitch,
                                    "start_time": float(n.start_time),
                                    "end_time": float(n.end_time),
                                    "velocity": n.velocity,
                                    "match_type": getattr(n, "match_type", "unaligned"),
                                    "error_category": getattr(n, "error_category", None),
                                    "signed_timing_error": float(getattr(n, "signed_timing_error", 0.0)),
                                    "error_cost": float(getattr(n, "error_cost", 0.0)),
                                }
                                for n in performance.reference_notes
                            ]
                            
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
                            refined_start_time = float(session.performance_notes[refined_start_idx].start_time)
                            refined_end_time = float(session.performance_notes[refined_end_idx].end_time)
                            updated_span_data["start_time"] = refined_start_time
                            updated_span_data["end_time"] = refined_end_time
                            updated_span_data["analysis_results"] = analysis_results
                            logger.info(f"DTW alignment complete: indices {refined_start_idx}-{refined_end_idx}")
                            logger.info(f"Times refined: user input ({new_start_time}, {new_end_time}) -> DTW result ({refined_start_time}, {refined_end_time})")
                        else:
                            logger.warning("DTW alignment failed, keeping user-entered times without refinement")
                            updated_span_data["start_time"] = new_start_time if new_start_time is not None else old_start_time
                            updated_span_data["end_time"] = new_end_time if new_end_time is not None else old_end_time
                            # Preserve existing analysis_results since DTW failed
                            if "analysis_results" in matching_span:
                                updated_span_data["analysis_results"] = matching_span["analysis_results"]
                    else:
                        logger.warning("Invalid span or reference not found, keeping user-entered times")
                        updated_span_data["start_time"] = new_start_time if new_start_time is not None else old_start_time
                        updated_span_data["end_time"] = new_end_time if new_end_time is not None else old_end_time
                        # Preserve existing analysis_results 
                        if "analysis_results" in matching_span:
                            updated_span_data["analysis_results"] = matching_span["analysis_results"]
                else:
                    # Times haven't changed, preserve all existing data including analysis_results
                    logger.info("Times unchanged, preserving all existing data")
                    updated_span_data["start_time"] = new_start_time if new_start_time is not None else old_start_time
                    updated_span_data["end_time"] = new_end_time if new_end_time is not None else old_end_time
                    # matching_span already copied, so analysis_results should already be in updated_span_data
                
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
        success = update_session_spans(session_id_int, updated_spans, DB_PATH)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update session spans",
            )

        # Return the updated spans so frontend can see the refined times and analysis
        return {
            "message": "Session spans updated successfully",
            "session_id": session_id_int,
            "spans": updated_spans,
        }

    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid session ID format: {session_id}",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating session spans: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error updating session spans: {str(e)}",
        )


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
            "id": f"sess-{session_id}",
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
            session_id = session_summary["id"]
            session_detail = get_session_by_id(session_id, DB_PATH)
            
            if not session_detail or not session_detail.get("spans"):
                continue
            
            # Find spans matching this reference
            for span in session_detail["spans"]:
                if span.get("ref_id") == reference_id:
                    dtw_cost = span.get("analysis_results", {}).get("dtw_cost", 0)
                    
                    # Normalize DTW cost to alignment score (0-100)
                    # Lower cost = better performance
                    # Normalize by reference note count
                    if ref_note_count > 0 and dtw_cost > 0:
                        normalized_cost = dtw_cost / ref_note_count
                        # Threshold is typically 20.0 per note
                        # Perfect match (0) -> 100, threshold (20) -> 0
                        alignment_score = max(0, min(100, 100 - (normalized_cost / 20.0 * 100)))
                    else:
                        # If no cost or no notes, default to 0
                        alignment_score = 0.0
                    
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
                        "date": date,
                        "alignment_score": round(alignment_score, 1),
                        "dtw_cost": float(dtw_cost),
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

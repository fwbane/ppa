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
        # Handle both 'sess-123' and '123' formats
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
        # Preserve all other span data (ref_id, ref_title, analysis_results, etc.)
        updated_spans = []
        for updated_span in spans:
            # Find matching span in existing session by ref_id and start_note_index
            matching_span = None
            for existing_span in existing_session.get("spans", []):
                if (
                    existing_span.get("ref_id") == updated_span.get("ref_id")
                    and existing_span.get("start_note_index") == updated_span.get("start_note_index")
                ):
                    matching_span = existing_span
                    break

            if matching_span:
                # Update start_time and end_time, preserve everything else
                updated_span_data = matching_span.copy()
                updated_span_data["start_time"] = updated_span.get("start_time", matching_span.get("start_time", 0.0))
                updated_span_data["end_time"] = updated_span.get("end_time", matching_span.get("end_time", 0.0))
                updated_spans.append(updated_span_data)
            else:
                # If no match found, use the updated span as-is
                logger.warning(f"No matching span found for ref_id {updated_span.get('ref_id')}, using provided data")
                updated_spans.append(updated_span)

        # Update in database
        success = update_session_spans(session_id_int, updated_spans, DB_PATH)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update session spans",
            )

        return {
            "message": "Session spans updated successfully",
            "session_id": session_id_int,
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

    # Create temporary file for upload
    temp_file = None
    temp_file_path = None

    try:
        # Check for existing session by original filename BEFORE processing
        logger.info(f"Checking for existing session with filename: {file.filename}")
        existing_session = get_session_by_filename(file.filename, DB_PATH)
        existing_session_id = existing_session["id"] if existing_session else None

        # Save uploaded file to temporary location
        suffix = Path(file.filename).suffix
        with tempfile.NamedTemporaryFile(
            delete=False, suffix=suffix
        ) as temp_file:
            shutil.copyfileobj(file.file, temp_file)
            temp_file_path = temp_file.name

        logger.info(f"Uploaded file saved to: {temp_file_path}")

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

        # Save to database using original filename (not temp path)
        # If existing session, this will update it; otherwise create new
        logger.info("Saving session to database...")
        session_id = session.save_to_db(DB_PATH, original_filename=file.filename)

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
    finally:
        # Clean up temporary file
        if temp_file_path and os.path.exists(temp_file_path):
            try:
                os.unlink(temp_file_path)
                logger.info(f"Cleaned up temporary file: {temp_file_path}")
            except Exception as e:
                logger.warning(f"Failed to delete temporary file: {e}")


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
    finally:
        # Clean up temporary file
        if temp_file_path and os.path.exists(temp_file_path):
            try:
                os.unlink(temp_file_path)
            except Exception as e:
                logger.warning(f"Failed to delete temporary file: {e}")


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

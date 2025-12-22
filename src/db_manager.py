import json
import os
import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from src.common import get_logger
from src.load_midi import create_pitch_vector, load_midi_notes

logger = get_logger(__name__)


def convert_numpy_types(obj: Any) -> Any:
    """
    Recursively convert NumPy types to native Python types for JSON serialization.
    
    Args:
        obj: Any object that may contain NumPy types
        
    Returns:
        Object with NumPy types converted to native Python types
    """
    try:
        import numpy as np
        
        if isinstance(obj, np.integer):
            return int(obj)
        elif isinstance(obj, np.floating):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, dict):
            return {key: convert_numpy_types(value) for key, value in obj.items()}
        elif isinstance(obj, (list, tuple)):
            return [convert_numpy_types(item) for item in obj]
        else:
            return obj
    except ImportError:
        # NumPy not available, return object as-is
        return obj


DB_PATH = "./data/reference_library.db"
TEST_DB_PATH = "./data/reference_library_test.db"
REF_TABLE = "reference_midis"
SESSION_TABLE = "practice_sessions"


def _column_exists(cursor, table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table."""
    cursor.execute(f"PRAGMA table_info({table_name})")
    columns = [row[1] for row in cursor.fetchall()]
    return column_name in columns


def init_db(db_path: str = DB_PATH):
    """Initializes the SQLite database and creates both reference and session tables."""
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # 1. Reference MIDI Table (Existing)
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {REF_TABLE} (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                composer TEXT,
                performer TEXT,
                filename TEXT NOT NULL UNIQUE,
                note_count INTEGER,
                feature_vector TEXT
            )
        """)

        # 2. Practice Sessions Table (NEW)
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
                id INTEGER PRIMARY KEY,
                timestamp TEXT NOT NULL,          -- File creation time (ISO format)
                filename TEXT NOT NULL UNIQUE,    -- Path/name of the recording file
                duration REAL,                    -- Total duration in seconds
                spans_data TEXT,                   -- JSON list of identified spans and analysis results
                user_score REAL,                  -- User-provided score or rating
                audio_filepath TEXT               -- Path to the recorded audio file
            )
        """)

        # 3. Migrate existing tables if needed (add missing columns)
        # Check if table exists first
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (SESSION_TABLE,)
        )
        table_exists = cursor.fetchone() is not None
        
        if table_exists:
            # Check if user_score column exists, if not add it
            if not _column_exists(cursor, SESSION_TABLE, "user_score"):
                logger.info("Adding user_score column to practice_sessions table")
                try:
                    cursor.execute(f"ALTER TABLE {SESSION_TABLE} ADD COLUMN user_score REAL DEFAULT 0.0")
                except sqlite3.OperationalError as e:
                    logger.warning(f"Could not add user_score column: {e}")
            
            # Check if audio_filepath column exists, if not add it
            if not _column_exists(cursor, SESSION_TABLE, "audio_filepath"):
                logger.info("Adding audio_filepath column to practice_sessions table")
                try:
                    cursor.execute(f"ALTER TABLE {SESSION_TABLE} ADD COLUMN audio_filepath TEXT DEFAULT ''")
                except sqlite3.OperationalError as e:
                    logger.warning(f"Could not add audio_filepath column: {e}")

        conn.commit()
        print(f"Database initialized at {db_path}.")
    except sqlite3.Error as e:
        print(f"Error initializing database: {e}")
        logger.error(f"Error initializing database: {e}")
    finally:
        if conn:
            conn.close()


# --- Reference MIDI Functions (Already updated, retaining here for completeness) ---


def add_reference_midi(
    filepath: str,
    title: str = "Unknown",
    composer: str = "Unknown",
    performer: str = "Unknown",
    db_path: str = DB_PATH,
) -> Optional[int]:
    """
    Adds a new reference MIDI or returns the ID of the existing one.
    """
    conn = None
    if title == "Unknown":
        title = os.path.basename(filepath)
    note_events = load_midi_notes(filepath)
    feature_vector = create_pitch_vector(note_events)
    feature_vector = ",".join([str(p) for p in feature_vector])
    note_count = len(note_events)
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check for Existing Entry by filepath
        cursor.execute(
            f"SELECT id FROM {REF_TABLE} WHERE filename = ?", (filepath,)
        )
        existing = cursor.fetchone()

        if existing:
            existing_id = existing[0]
            logger.info(
                "Reference file '%s' already exists in DB with ID: %s. Skipping duplicate.",
                filepath,
                existing_id,
            )
            return existing_id

        # Insert New Entry
        # Convert "Unknown" values to None (NULL) for database insertion
        values = (
            title if title != "Unknown" else None,
            composer if composer != "Unknown" else None,
            performer if performer != "Unknown" else None,
            filepath if filepath != "Unknown" else None,
            note_count if note_count != "Unknown" else None,
            feature_vector if feature_vector != "Unknown" else None,
        )
        cursor.execute(
            f"""
            INSERT INTO {REF_TABLE} (title, composer, performer, filename, note_count, feature_vector)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            values,
        )

        conn.commit()
        new_id = cursor.lastrowid
        logger.debug("Added new reference '%s'. New ID: %s", title, new_id)
        return new_id

    except sqlite3.Error as e:
        logger.info("Error processing reference: %s", e)
        return None
    finally:
        if conn:
            conn.close()


def update_reference(
    reference_id: int,
    title: Optional[str] = None,
    composer: Optional[str] = None,
    performer: Optional[str] = None,
    db_path: str = DB_PATH,
) -> bool:
    """
    Updates metadata for an existing reference.
    
    Args:
        reference_id: The reference ID to update
        title: Optional new title
        composer: Optional new composer
        performer: Optional new performer
        db_path: Path to database file
        
    Returns:
        True if update was successful, False otherwise
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if reference exists
        cursor.execute(
            f"SELECT id FROM {REF_TABLE} WHERE id = ?", (reference_id,)
        )
        if not cursor.fetchone():
            logger.warning(f"Reference {reference_id} not found for update")
            return False

        # Build update query dynamically based on provided fields
        updates = []
        values = []
        
        if title is not None:
            updates.append("title = ?")
            values.append(title if title != "Unknown" else None)
        if composer is not None:
            updates.append("composer = ?")
            values.append(composer if composer != "Unknown" else None)
        if performer is not None:
            updates.append("performer = ?")
            values.append(performer if performer != "Unknown" else None)

        if not updates:
            logger.warning("No fields to update")
            return False

        values.append(reference_id)
        update_query = f"UPDATE {REF_TABLE} SET {', '.join(updates)} WHERE id = ?"
        
        cursor.execute(update_query, values)
        conn.commit()
        logger.info(f"Updated reference {reference_id}")
        return True

    except sqlite3.Error as e:
        logger.error(f"Error updating reference: {e}")
        return False
    finally:
        if conn:
            conn.close()


def get_all_references(db_path: str = DB_PATH) -> List[Dict]:
    """Retrieves all references from the database."""
    # ... (function body remains the same) ...
    conn = None
    references = []
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute(
            f"SELECT id, title, composer, performer, filename, note_count, feature_vector FROM {REF_TABLE}"
        )
        rows = cursor.fetchall()

        cols = [column[0] for column in cursor.description]

        for row in rows:
            ref_data = dict(zip(cols, row))
            if ref_data['feature_vector']:
                feature_vector = list(map(int, ref_data['feature_vector'].split(',')))
                ref_data['feature_vector'] = feature_vector            
            references.append(ref_data)

        return references
    except sqlite3.Error as e:
        logger.info("Error retrieving references: %s", e)
        return []
    finally:
        if conn:
            conn.close()


def get_reference_by_id(id: int, db_path: str = DB_PATH) -> Dict:
    """Retrieves reference with corresponding id from the database."""
    conn = None
    references = []
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute(
            f"SELECT id, title, composer, performer, filename, note_count, feature_vector FROM {REF_TABLE} WHERE id = ?",
            (id,),
        )
        row = cursor.fetchone()

        cols = [column[0] for column in cursor.description]

        if not row:
            return None

        ref_data = dict(zip(cols, row))
        if ref_data['feature_vector']:
            feature_vector = list(map(int, ref_data['feature_vector'].split(',')))
            ref_data['feature_vector'] = feature_vector

        return ref_data
    except sqlite3.Error as e:
        logger.info("Error retrieving reference: %s", e)
        return []
    finally:
        if conn:
            conn.close()

# --- Practice Session Functions (NEW) ---


def _ensure_span_id(span: dict) -> dict:
    """Ensure a span has a unique ID. If it doesn't have one, generate a new UUID."""
    if "span_id" not in span or not span["span_id"]:
        span["span_id"] = str(uuid.uuid4())
    return span


NOTE_SCHEMA_DEFAULTS = {
    "pitch": 0,
    "start_time": 0.0,
    "end_time": 0.0,
    "duration": 0.0,
    "velocity": 0,
    "match_type": "unaligned",
    "error_category": "0",
    "signed_timing_error": 0.0,
    "pitch_mismatch_error": 0,
    "duration_error": 0.0,
    "tempo_evenness": 0.0,
    "dynamic_jerkiness": 0.0,
    "timing_error_category": "0",
    "pitch_error_category": "0",
    "duration_error_category": "0",
    "dynamic_jerkiness_category": "0",
    "tempo_evenness_category": "0",
    "error_cost": 0.0,
    "ref_note_index": -1,
    "mapped_start_time": 0.0,
    "previous_time_offset": 0.0,
    "next_time_offset": 0.0,
}


def _ensure_note_schema(note: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a serialized note dictionary to include all expected attributes."""
    sanitized: Dict[str, Any] = {}
    for key, default in NOTE_SCHEMA_DEFAULTS.items():
        sanitized[key] = note.get(key, default)

    start_time = float(sanitized["start_time"])
    end_time = float(sanitized["end_time"])
    duration_value = sanitized.get("duration")
    if duration_value is None or duration_value == 0.0:
        duration_value = end_time - start_time

    sanitized["pitch"] = int(sanitized["pitch"])
    sanitized["velocity"] = int(sanitized.get("velocity", 0))
    sanitized["start_time"] = start_time
    sanitized["end_time"] = end_time
    sanitized["duration"] = float(duration_value)
    sanitized["signed_timing_error"] = float(sanitized["signed_timing_error"])
    sanitized["duration_error"] = float(sanitized["duration_error"])
    sanitized["tempo_evenness"] = float(sanitized["tempo_evenness"])
    sanitized["dynamic_jerkiness"] = float(sanitized["dynamic_jerkiness"])
    sanitized["error_cost"] = float(sanitized["error_cost"])
    sanitized["mapped_start_time"] = float(sanitized["mapped_start_time"])
    sanitized["previous_time_offset"] = float(sanitized["previous_time_offset"])
    sanitized["next_time_offset"] = float(sanitized["next_time_offset"])
    sanitized["pitch_mismatch_error"] = int(sanitized["pitch_mismatch_error"])
    sanitized["ref_note_index"] = int(sanitized["ref_note_index"])

    str_fields = [
        "match_type",
        "error_category",
        "timing_error_category",
        "pitch_error_category",
        "duration_error_category",
        "dynamic_jerkiness_category",
        "tempo_evenness_category",
    ]
    for field in str_fields:
        sanitized[field] = str(sanitized.get(field, NOTE_SCHEMA_DEFAULTS[field]))

    return sanitized


def _sanitize_notes_list(notes: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Ensure each note dict in the list contains the full schema."""
    if not notes:
        return []
    sanitized_notes = []
    for note in notes:
        if isinstance(note, dict):
            sanitized_notes.append(_ensure_note_schema(note))
    return sanitized_notes


def _sanitize_span(span: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a span dictionary before storage or consumption."""
    span_copy = dict(span)
    analysis_results = span_copy.get("analysis_results") or {}
    if not isinstance(analysis_results, dict):
        analysis_results = {}

    notes = analysis_results.get("notes")
    reference_notes = analysis_results.get("reference_notes")

    analysis_results["notes"] = _sanitize_notes_list(notes)
    analysis_results["reference_notes"] = _sanitize_notes_list(reference_notes)

    span_copy["analysis_results"] = analysis_results
    return span_copy


def _sanitize_spans(spans: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Apply schema normalization to every span in a list."""
    if not spans:
        return []
    return [_sanitize_span(span) for span in spans]


def add_practice_session(
    timestamp: str,
    filename: str,
    duration: float,
    spans_analysis: List[Dict[str, Any]],
    db_path: str = DB_PATH,
    user_score: float = 0.0,
    audio_filepath: str = "",
    session_id: Optional[int] = None,
) -> Optional[int]:
    """
    Adds a new practice session record, including the results of the span analysis.
    If session_id is provided, updates that session. Otherwise, if a session with the same filename already exists, 
    returns the existing ID instead of creating a duplicate.
    """
    # Ensure all spans have IDs before saving
    spans_analysis = [_ensure_span_id(span.copy()) for span in spans_analysis]
    sanitized_spans = _sanitize_spans(spans_analysis)
    
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # If session_id is provided, update that specific session
        if session_id is not None:
            # Verify the session exists
            cursor.execute(
                f"SELECT id FROM {SESSION_TABLE} WHERE id = ?", (session_id,)
            )
            existing = cursor.fetchone()
            
            if existing:
                logger.info(
                    "Updating existing practice session ID: %s with new data.",
                    session_id,
                )
                # Update the spans_data for the existing session
                spans_json = json.dumps(
                    convert_numpy_types(sanitized_spans)
                )
                cursor.execute(
                    f"UPDATE {SESSION_TABLE} SET spans_data = ?, duration = ?, timestamp = ?, filename = ? WHERE id = ?",
                    (spans_json, duration, timestamp, filename, session_id),
                )
                conn.commit()
                logger.info("Updated practice session: ID %s", session_id)
                return session_id
            else:
                logger.warning(
                    "Session ID %s not found, will create new session instead.",
                    session_id,
                )

        # Check for Existing Entry by filename
        cursor.execute(
            f"SELECT id FROM {SESSION_TABLE} WHERE filename = ?", (filename,)
        )
        existing = cursor.fetchone()

        if existing:
            existing_id = existing[0]
            logger.info(
                "Practice session with filename '%s' already exists in DB with ID: %s. Updating spans data.",
                filename,
                existing_id,
            )
            # Update the spans_data for the existing session
            # Convert NumPy types to native Python types before JSON serialization
            spans_analysis_clean = convert_numpy_types(sanitized_spans)
            spans_json = json.dumps(spans_analysis_clean)
            cursor.execute(
                f"UPDATE {SESSION_TABLE} SET spans_data = ?, duration = ?, timestamp = ? WHERE id = ?",
                (spans_json, duration, timestamp, existing_id),
            )
            conn.commit()
            logger.info("Updated practice session: ID %s", existing_id)
            return existing_id

        # Convert the complex list of spans into a JSON string for storage
        # Convert NumPy types to native Python types before JSON serialization
        spans_analysis_clean = convert_numpy_types(sanitized_spans)
        spans_json = json.dumps(spans_analysis_clean)

        cursor.execute(
            f"""
            INSERT INTO {SESSION_TABLE} (timestamp, filename, duration, spans_data, user_score, audio_filepath)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (timestamp, filename, duration, spans_json, user_score, audio_filepath),
        )

        conn.commit()
        new_id = cursor.lastrowid
        logger.info("Added new practice session: ID %s", new_id)
        return new_id

    except sqlite3.IntegrityError:
        # Fallback: This should not happen if we check first, but handle it gracefully
        logger.warning(
            "Integrity error: Session with filename '%s' already exists (should have been caught by check).",
            filename,
        )
        # Try to get the existing ID
        try:
            cursor.execute(
                f"SELECT id FROM {SESSION_TABLE} WHERE filename = ?",
                (filename,),
            )
            existing = cursor.fetchone()
            if existing:
                return existing[0]
        except Exception:
            pass
        return None
    except sqlite3.Error as e:
        logger.error("Error adding practice session: %s", e)
        return None
    finally:
        if conn:
            conn.close()


def get_session_by_filename(
    filename: str, db_path: str = DB_PATH
) -> Optional[Dict]:
    """
    Retrieves a practice session by filename (checks by basename to handle different paths).
    Returns the session data if found, None otherwise.
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Get basename for comparison
        filename_basename = os.path.basename(filename)

        # Check for exact filename match first
        cursor.execute(
            f"SELECT id, timestamp, filename, duration, spans_data, user_score, audio_filepath FROM {SESSION_TABLE} WHERE filename = ?",
            (filename,),
        )
        row = cursor.fetchone()

        # If not found, check by basename
        if not row:
            cursor.execute(
                f"SELECT id, timestamp, filename, duration, spans_data, user_score, audio_filepath FROM {SESSION_TABLE}",
            )
            all_rows = cursor.fetchall()
            for r in all_rows:
                stored_filename = r[2]  # filename is at index 2
                if os.path.basename(stored_filename) == filename_basename:
                    row = r
                    break

        if not row:
            return None

        cols = ["id", "timestamp", "filename", "duration", "spans_data", "user_score", "audio_filepath"]
        session_data = dict(zip(cols, row))

        # Convert the JSON string back into a Python list/dict structure
        if session_data["spans_data"]:
            spans = json.loads(session_data["spans_data"])
            session_data["spans"] = _sanitize_spans(spans)
        else:
            session_data["spans"] = []
        del session_data["spans_data"]  # Clean up the raw JSON key

        return session_data

    except sqlite3.Error as e:
        logger.error(f"Error retrieving session by filename: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_session_by_id(
    session_id: int, db_path: str = DB_PATH
) -> Optional[Dict]:
    """Retrieves a single practice session record and parses the spans data."""
    # Log the absolute path being used
    abs_db_path = os.path.abspath(db_path)
    logger.info(f"=== GET_SESSION_BY_ID (session {session_id}) ===")
    logger.info(f"Database path: {abs_db_path}")
    
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute(
            f"SELECT id, timestamp, filename, duration, spans_data, user_score, audio_filepath FROM {SESSION_TABLE} WHERE id = ?",
            (session_id,),
        )
        row = cursor.fetchone()

        if not row:
            return None

        cols = ["id", "timestamp", "filename", "duration", "spans_data", "user_score", "audio_filepath"]
        session_data = dict(zip(cols, row))

        # Convert the JSON string back into a Python list/dict structure
        if session_data["spans_data"]:
            spans = json.loads(session_data["spans_data"])
            session_data["spans"] = _sanitize_spans(spans)
            # Log first span for debugging
            if session_data["spans"]:
                first_span = session_data["spans"][0]
                logger.info(f"GET - First span: start={first_span.get('start_time')}, end={first_span.get('end_time')}")
        else:
            session_data["spans"] = []
        del session_data["spans_data"]  # Clean up the raw JSON key

        return session_data

    except sqlite3.Error as e:
        print(f"Error retrieving session: {e}")
        return None
    finally:
        if conn:
            conn.close()


def update_session_spans(
    session_id: int,
    spans_analysis: List[Dict[str, Any]],
    db_path: str = DB_PATH,
) -> bool:
    """
    Updates the spans_data for an existing practice session.
    
    Args:
        session_id: The session ID to update
        spans_analysis: Updated list of span analysis data
        db_path: Path to database file
        
    Returns:
        True if update was successful, False otherwise
    """
    # Log the absolute path being used
    abs_db_path = os.path.abspath(db_path)
    logger.info(f"=== UPDATE_SESSION_SPANS ===")
    logger.info(f"Database path: {abs_db_path}")
    logger.info(f"Database exists: {os.path.exists(abs_db_path)}")
    
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if session exists and get current data
        cursor.execute(
            f"SELECT id, spans_data FROM {SESSION_TABLE} WHERE id = ?", (session_id,)
        )
        existing = cursor.fetchone()
        if not existing:
            logger.warning(f"Session {session_id} not found for update")
            return False
        
        # Log current state BEFORE update
        if existing[1]:
            current_spans = json.loads(existing[1])
            if current_spans:
                first_span = current_spans[0]
                logger.info(f"BEFORE UPDATE - First span: start={first_span.get('start_time')}, end={first_span.get('end_time')}")

        sanitized_spans = _sanitize_spans(spans_analysis)
        # Convert the spans to JSON string
        # Convert NumPy types to native Python types before JSON serialization
        spans_analysis_clean = convert_numpy_types(sanitized_spans)
        spans_json = json.dumps(spans_analysis_clean)
        
        # Log what we're about to save
        if sanitized_spans:
            first_new_span = sanitized_spans[0]
            logger.info(f"SAVING - First span: start={first_new_span.get('start_time')}, end={first_new_span.get('end_time')}")
        
        logger.info(f"Updating session {session_id} with {len(sanitized_spans)} spans")

        # Update the spans_data
        cursor.execute(
            f"UPDATE {SESSION_TABLE} SET spans_data = ? WHERE id = ?",
            (spans_json, session_id),
        )
        
        rows_affected = cursor.rowcount
        logger.info(f"UPDATE query executed, rows affected: {rows_affected}")

        conn.commit()
        logger.info(f"Committed transaction for session {session_id}")
        
        # Verify the update by reading back the data
        cursor.execute(
            f"SELECT spans_data FROM {SESSION_TABLE} WHERE id = ?", (session_id,)
        )
        result = cursor.fetchone()
        if result and result[0]:
            verified_spans = json.loads(result[0])
            if verified_spans:
                first_verified = verified_spans[0]
                logger.info(f"AFTER UPDATE - First span: start={first_verified.get('start_time')}, end={first_verified.get('end_time')}")
            logger.info(f"Verified: Session {session_id} spans_data updated successfully")
        else:
            logger.warning(f"Warning: Could not verify update for session {session_id}")
        
        return True

    except sqlite3.Error as e:
        logger.error(f"Error updating session spans: {e}")
        return False
    finally:
        if conn:
            conn.close()


def get_all_sessions(db_path: str = DB_PATH) -> List[Dict]:
    """
    Retrieves all practice sessions from the database.
    Returns a list of sessions with basic info for listing purposes.
    """
    conn = None
    sessions = []
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute(
            f"SELECT id, timestamp, filename, duration, user_score, audio_filepath FROM {SESSION_TABLE} ORDER BY timestamp DESC"
        )
        rows = cursor.fetchall()

        cols = ["id", "timestamp", "filename", "duration", "user_score", "audio_filepath"]

        for row in rows:
            session_data = dict(zip(cols, row))
            # Extract title from filename (basename without extension)
            filename = session_data["filename"]
            title = os.path.basename(filename)
            if title.endswith(".mid"):
                title = title[:-4]

            # Format for frontend
            session_info = {
                "id": session_data["id"],
                "title": title,
                "date": session_data["timestamp"].split("T")[0]
                if "T" in session_data["timestamp"]
                else session_data["timestamp"][:10],
                "status": "Analyzed",  # Default status,
                "duration": session_data["duration"],
                "user_score": session_data["user_score"],
                "audio_filepath": session_data["audio_filepath"],
            }
            sessions.append(session_info)

        return sessions
    except sqlite3.Error as e:
        logger.info("Error retrieving sessions: %s", e)
        return []
    finally:
        if conn:
            conn.close()

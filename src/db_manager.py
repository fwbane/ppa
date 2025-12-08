import json
import os
import sqlite3
from typing import Any, Dict, List, Optional

from src.common import get_logger
from src.load_midi import create_pitch_vector, load_midi_notes

logger = get_logger(__name__)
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


# --- Practice Session Functions (NEW) ---


def add_practice_session(
    timestamp: str,
    filename: str,
    duration: float,
    spans_analysis: List[Dict[str, Any]],
    db_path: str = DB_PATH,
    user_score: float = 0.0,
    audio_filepath: str = "",
) -> Optional[int]:
    """
    Adds a new practice session record, including the results of the span analysis.
    If a session with the same filename already exists, returns the existing ID instead of creating a duplicate.
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check for Existing Entry by filename
        cursor.execute(
            f"SELECT id FROM {SESSION_TABLE} WHERE filename = ?", (filename,)
        )
        existing = cursor.fetchone()

        if existing:
            existing_id = existing[0]
            logger.info(
                "Practice session with filename '%s' already exists in DB with ID: %s. Skipping duplicate.",
                filename,
                existing_id,
            )
            return existing_id

        # Convert the complex list of spans into a JSON string for storage
        spans_json = json.dumps(spans_analysis)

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
            session_data["spans"] = json.loads(session_data["spans_data"])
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
            session_data["spans"] = json.loads(session_data["spans_data"])
        del session_data["spans_data"]  # Clean up the raw JSON key

        return session_data

    except sqlite3.Error as e:
        print(f"Error retrieving session: {e}")
        return None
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
                "id": f"sess-{session_data['id']}",  # Frontend expects string IDs like 'sess-101'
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

import json
import os
import sqlite3
import uuid
from collections import defaultdict
from typing import Any

from src.alignmentResult import AlignmentResult
from src.common import get_logger
from src.load_midi import create_pitch_vector, load_midi_notes

logger = get_logger(__name__)


def convert_numpy_types(obj: object) -> object:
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
        elif isinstance(obj, list | tuple):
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
SPANS_TABLE = "practice_spans"
NOTES_TABLE = "performance_notes"


def _column_exists(cursor: sqlite3.Cursor, table_name: str, column_name: str) -> bool:
    """Check if a column exists in a table."""
    cursor.execute(f"PRAGMA table_info({table_name})")
    columns = [row[1] for row in cursor.fetchall()]
    return column_name in columns


def init_db(db_path: str = DB_PATH) -> None:
    """Initializes the SQLite database and creates all tables with normalized schema."""
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Enable foreign keys
        cursor.execute("PRAGMA foreign_keys = ON")

        # 1. Reference MIDI Table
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

        # 2. Practice Sessions Table (normalized - no spans_data JSON blob)
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
                id INTEGER PRIMARY KEY,
                timestamp TEXT NOT NULL,
                filename TEXT NOT NULL UNIQUE,
                duration REAL,
                user_score REAL DEFAULT 0.0,
                audio_filepath TEXT DEFAULT ''
            )
        """)

        # 3. Practice Spans Table (normalized from JSON)
        # Note: reference_id foreign key is not strictly enforced to allow orphaned spans
        # (spans referencing deleted references) and for backward compatibility with tests
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {SPANS_TABLE} (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL,
                reference_id INTEGER NOT NULL DEFAULT 0,
                span_uuid TEXT,
                start_note_index INTEGER,
                end_note_index INTEGER,
                start_time REAL,
                end_time REAL,
                dtw_cost REAL,
                ref_title TEXT,
                num_right_notes INTEGER DEFAULT 0,
                percent_right_notes REAL DEFAULT 0.0,
                num_wrong_notes INTEGER DEFAULT 0,
                num_extra_notes INTEGER DEFAULT 0,
                num_missed_notes INTEGER DEFAULT 0,
                notes_per_second REAL DEFAULT 0.0,
                avg_absolute_duration_error REAL DEFAULT 0.0,
                avg_absolute_tempo_evenness REAL DEFAULT 0.0,
                avg_absolute_dynamic_jerkiness REAL DEFAULT 0.0,
                togetherness_score REAL DEFAULT 0.0,
                average_onset_error REAL DEFAULT 0.0,
                num_notes INTEGER DEFAULT 0,
                normalized_dtw_cost REAL DEFAULT 0.0,
                detailed_stats TEXT,
                FOREIGN KEY(session_id) REFERENCES {SESSION_TABLE}(id) ON DELETE CASCADE
            )
        """)

        # Migration for existing databases: add columns if they don't exist
        new_columns = [
            ("num_right_notes", "INTEGER DEFAULT 0"),
            ("percent_right_notes", "REAL DEFAULT 0.0"),
            ("num_wrong_notes", "INTEGER DEFAULT 0"),
            ("num_extra_notes", "INTEGER DEFAULT 0"),
            ("num_missed_notes", "INTEGER DEFAULT 0"),
            ("notes_per_second", "REAL DEFAULT 0.0"),
            ("avg_absolute_duration_error", "REAL DEFAULT 0.0"),
            ("avg_absolute_tempo_evenness", "REAL DEFAULT 0.0"),
            ("avg_absolute_dynamic_jerkiness", "REAL DEFAULT 0.0"),
            ("togetherness_score", "REAL DEFAULT 0.0"),
            ("average_onset_error", "REAL DEFAULT 0.0"),
            ("num_notes", "INTEGER DEFAULT 0"),
            ("normalized_dtw_cost", "REAL DEFAULT 0.0"),
            ("detailed_stats", "TEXT"),
        ]
        for col_name, col_def in new_columns:
            if not _column_exists(cursor, SPANS_TABLE, col_name):
                cursor.execute(
                    f"ALTER TABLE {SPANS_TABLE} ADD COLUMN {col_name} {col_def}"
                )
                logger.info(f"Added missing column {col_name} to {SPANS_TABLE}")

        # 4. Performance Notes Table (normalized from JSON)
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {NOTES_TABLE} (
                id INTEGER PRIMARY KEY,
                span_id INTEGER NOT NULL,
                ref_note_index INTEGER DEFAULT -1,
                pitch INTEGER,
                start_time REAL,
                end_time REAL,
                duration REAL,
                velocity INTEGER,
                cluster_id INTEGER DEFAULT -1,
                match_type TEXT DEFAULT 'unaligned',
                error_category TEXT DEFAULT '0',
                signed_timing_error REAL DEFAULT 0.0,
                pitch_mismatch_error INTEGER DEFAULT 0,
                duration_error REAL DEFAULT 0.0,
                tempo_evenness REAL DEFAULT 0.0,
                dynamic_jerkiness REAL DEFAULT 0.0,
                timing_error_category TEXT DEFAULT '0',
                pitch_error_category TEXT DEFAULT '0',
                duration_error_category TEXT DEFAULT '0',
                dynamic_jerkiness_category TEXT DEFAULT '0',
                tempo_evenness_category TEXT DEFAULT '0',
                error_cost REAL DEFAULT 0.0,
                mapped_start_time REAL DEFAULT 0.0,
                previous_time_offset REAL DEFAULT 0.0,
                next_time_offset REAL DEFAULT 0.0,
                FOREIGN KEY(span_id) REFERENCES {SPANS_TABLE}(id) ON DELETE CASCADE
            )
        """)

        # 5. Reference Notes Table (for caching reference MIDI notes)
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS reference_notes (
                id INTEGER PRIMARY KEY,
                reference_id INTEGER NOT NULL,
                pitch INTEGER NOT NULL,
                start_time REAL NOT NULL,
                end_time REAL NOT NULL,
                duration REAL NOT NULL,
                velocity INTEGER NOT NULL,
                cluster_id INTEGER DEFAULT -1,
                previous_time_offset REAL DEFAULT 0.0,
                next_time_offset REAL DEFAULT 0.0,
                FOREIGN KEY(reference_id) REFERENCES {REF_TABLE}(id) ON DELETE CASCADE
            )
        """)

        # 6. Session Notes Table (for caching raw session MIDI notes)
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS session_notes (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL,
                pitch INTEGER NOT NULL,
                start_time REAL NOT NULL,
                end_time REAL NOT NULL,
                duration REAL NOT NULL,
                velocity INTEGER NOT NULL,
                cluster_id INTEGER DEFAULT -1,
                previous_time_offset REAL DEFAULT 0.0,
                next_time_offset REAL DEFAULT 0.0,
                FOREIGN KEY(session_id) REFERENCES {SESSION_TABLE}(id) ON DELETE CASCADE
            )
        """)

        # 7. Create indexes for performance
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_spans_session ON {SPANS_TABLE}(session_id)"
        )
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_spans_reference ON {SPANS_TABLE}(reference_id)"
        )
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_notes_span ON {NOTES_TABLE}(span_id)"
        )
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_notes_ref_index ON {NOTES_TABLE}(ref_note_index, span_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_ref_notes_ref ON reference_notes(reference_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_ref_notes_time ON reference_notes(reference_id, start_time)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_notes_session ON session_notes(session_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_notes_time ON session_notes(session_id, start_time)"
        )

        conn.commit()
        print(f"Database initialized at {db_path}.")
    except sqlite3.Error as e:
        print(f"Error initializing database: {e}")
        logger.error(f"Error initializing database: {e}")
    finally:
        if conn:
            conn.close()


# --- Reference MIDI Functions (Already updated, retaining here for completeness) ---


def _store_reference_notes(
    cursor: sqlite3.Cursor, reference_id: int, notes: list
) -> None:
    """
    Store reference notes in the database for fast access.

    Args:
        cursor: Database cursor
        reference_id: Reference ID to associate notes with
        notes: List of Note objects
    """
    # Delete any existing notes for this reference (in case of re-import)
    cursor.execute(
        "DELETE FROM reference_notes WHERE reference_id = ?", (reference_id,)
    )

    # Insert notes
    for note in notes:
        cursor.execute(
            """
            INSERT INTO reference_notes
            (reference_id, pitch, start_time, end_time, duration, velocity, cluster_id, previous_time_offset, next_time_offset)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reference_id,
                int(note.pitch),
                float(note.start_time),
                float(note.end_time),
                float(note.duration),
                int(note.velocity),
                int(note.cluster_id),
                float(note.previous_time_offset),
                float(note.next_time_offset),
            ),
        )
    logger.debug(f"Stored {len(notes)} reference notes for reference_id {reference_id}")


def _store_session_notes(cursor: sqlite3.Cursor, session_id: int, notes: list) -> None:
    """
    Store raw session notes in the database for fast access.

    Args:
        cursor: Database cursor
        session_id: Session ID to associate notes with
        notes: List of Note objects
    """
    # Delete any existing notes for this session (in case of re-analysis)
    cursor.execute("DELETE FROM session_notes WHERE session_id = ?", (session_id,))

    # Insert notes
    for note in notes:
        cursor.execute(
            """
            INSERT INTO session_notes
            (session_id, pitch, start_time, end_time, duration, velocity, cluster_id, previous_time_offset, next_time_offset)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                int(note.pitch),
                float(note.start_time),
                float(note.end_time),
                float(note.duration),
                int(note.velocity),
                int(note.cluster_id),
                float(note.previous_time_offset),
                float(note.next_time_offset),
            ),
        )
    logger.debug(f"Stored {len(notes)} session notes for session_id {session_id}")


def get_reference_notes(reference_id: int, db_path: str = DB_PATH) -> list[dict]:
    """
    Get reference notes from database (fast, no MIDI parsing).

    Args:
        reference_id: Reference ID
        db_path: Path to database file

    Returns:
        List of note dictionaries
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT pitch, start_time, end_time, duration, velocity, cluster_id, previous_time_offset, next_time_offset
            FROM reference_notes
            WHERE reference_id = ?
            ORDER BY start_time
            """,
            (reference_id,),
        )

        rows = cursor.fetchall()
        notes = []
        for row in rows:
            notes.append(
                {
                    "pitch": int(row[0]),
                    "start_time": float(row[1]),
                    "end_time": float(row[2]),
                    "duration": float(row[3]),
                    "velocity": int(row[4]),
                    "cluster_id": int(row[5]),
                    "previous_time_offset": float(row[6]),
                    "next_time_offset": float(row[7]),
                }
            )

        return notes
    except sqlite3.Error as e:
        logger.error(f"Error retrieving reference notes: {e}")
        return []
    finally:
        if conn:
            conn.close()


def get_session_notes(
    session_id: int,
    start_time: float | None = None,
    end_time: float | None = None,
    padding: float = 0.5,
    db_path: str = DB_PATH,
) -> list[dict]:
    """
    Get session notes from database (fast, no MIDI parsing). Optionally filter by time window.

    Args:
        session_id: Session ID
        start_time: Optional start time filter
        end_time: Optional end time filter
        padding: Time padding in seconds
        db_path: Path to database file

    Returns:
        List of note dictionaries
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        if start_time is not None and end_time is not None:
            # Apply time window filter with padding
            s = start_time - padding
            e = end_time + padding
            cursor.execute(
                """
                SELECT pitch, start_time, end_time, duration, velocity, cluster_id, previous_time_offset, next_time_offset
                FROM session_notes
                WHERE session_id = ? AND (
                    (start_time >= ? AND start_time <= ?) OR
                    (end_time >= ? AND end_time <= ?) OR
                    (start_time <= ? AND end_time >= ?)
                )
                ORDER BY start_time
                """,
                (session_id, s, e, s, e, s, e),
            )
        else:
            # Return all notes
            cursor.execute(
                """
                SELECT pitch, start_time, end_time, duration, velocity, cluster_id, previous_time_offset, next_time_offset
                FROM session_notes
                WHERE session_id = ?
                ORDER BY start_time
                """,
                (session_id,),
            )

        rows = cursor.fetchall()
        notes = []
        for row in rows:
            notes.append(
                {
                    "pitch": int(row[0]),
                    "start_time": float(row[1]),
                    "end_time": float(row[2]),
                    "duration": float(row[3]),
                    "velocity": int(row[4]),
                    "cluster_id": int(row[5]),
                    "previous_time_offset": float(row[6]),
                    "next_time_offset": float(row[7]),
                }
            )

        return notes
    except sqlite3.Error as e:
        logger.error(f"Error retrieving session notes: {e}")
        return []
    finally:
        if conn:
            conn.close()


def add_reference_midi(
    filepath: str,
    title: str = "Unknown",
    composer: str = "Unknown",
    performer: str = "Unknown",
    db_path: str = DB_PATH,
) -> int | None:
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
        cursor.execute(f"SELECT id FROM {REF_TABLE} WHERE filename = ?", (filepath,))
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

        # Store reference notes in database for fast access
        _store_reference_notes(cursor, new_id, note_events)
        conn.commit()

        return new_id

    except sqlite3.Error as e:
        logger.info("Error processing reference: %s", e)
        return None
    finally:
        if conn:
            conn.close()


def update_reference(
    reference_id: int,
    title: str | None = None,
    composer: str | None = None,
    performer: str | None = None,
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
        cursor.execute(f"SELECT id FROM {REF_TABLE} WHERE id = ?", (reference_id,))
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


def get_all_references(db_path: str = DB_PATH) -> list[dict]:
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
            ref_data = dict(zip(cols, row, strict=False))
            if ref_data["feature_vector"]:
                feature_vector = list(map(int, ref_data["feature_vector"].split(",")))
                ref_data["feature_vector"] = feature_vector
            references.append(ref_data)

        return references
    except sqlite3.Error as e:
        logger.info("Error retrieving references: %s", e)
        return []
    finally:
        if conn:
            conn.close()


def get_reference_by_id(id: int, db_path: str = DB_PATH) -> dict:
    """Retrieves reference with corresponding id from the database."""
    conn = None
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

        ref_data = dict(zip(cols, row, strict=False))
        if ref_data["feature_vector"]:
            feature_vector = list(map(int, ref_data["feature_vector"].split(",")))
            ref_data["feature_vector"] = feature_vector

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
    "cluster_id": -1,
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


def _ensure_note_schema(note: dict[str, Any]) -> dict[str, Any]:
    """Normalize a serialized note dictionary to include all expected attributes."""
    sanitized: dict[str, Any] = {}
    for key, default in NOTE_SCHEMA_DEFAULTS.items():
        sanitized[key] = note.get(key, default)

    start_time = float(sanitized["start_time"])
    end_time = float(sanitized["end_time"])
    duration_value = sanitized.get("duration")
    if duration_value is None or duration_value == 0.0:
        duration_value = end_time - start_time

    sanitized["pitch"] = int(sanitized["pitch"])
    sanitized["velocity"] = int(sanitized.get("velocity", 0))
    sanitized["cluster_id"] = int(sanitized.get("cluster_id", -1))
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


def _sanitize_notes_list(
    notes: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Ensure each note dict in the list contains the full schema."""
    if not notes:
        return []
    sanitized_notes = []
    for note in notes:
        if isinstance(note, dict):
            sanitized_notes.append(_ensure_note_schema(note))
    return sanitized_notes


def _sanitize_span(span: dict[str, Any]) -> dict[str, Any]:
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


def _sanitize_spans(
    spans: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Apply schema normalization to every span in a list."""
    if not spans:
        return []
    return [_sanitize_span(span) for span in spans]


def _merge_span_update(
    existing: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """Overlay time/metadata from incoming without dropping stored analysis/notes."""
    merged = {k: v for k, v in existing.items() if k != "alignment_result"}
    inc = {k: v for k, v in incoming.items() if k != "alignment_result"}

    for key in (
        "ref_id",
        "ref_title",
        "start_time",
        "end_time",
        "start_note_index",
        "end_note_index",
    ):
        if key in inc and inc[key] is not None:
            merged[key] = inc[key]
    if inc.get("span_id"):
        merged["span_id"] = inc["span_id"]

    old_ar = merged.get("analysis_results")
    if not isinstance(old_ar, dict):
        old_ar = {}
    inc_ar = inc.get("analysis_results")
    if not isinstance(inc_ar, dict):
        inc_ar = {}

    inc_notes = inc_ar.get("notes") if isinstance(inc_ar.get("notes"), list) else []
    old_notes = old_ar.get("notes") if isinstance(old_ar.get("notes"), list) else []

    if len(inc_notes) > 0:
        merged["analysis_results"] = inc_ar
    elif len(old_notes) > 0 or int(old_ar.get("num_notes") or 0) > 0:
        merged["analysis_results"] = old_ar
    elif inc_ar:
        merged["analysis_results"] = inc_ar
    else:
        merged["analysis_results"] = old_ar

    return merged


def _insert_span_and_notes(
    cursor: sqlite3.Cursor,
    session_id: int,
    span: dict[str, Any] | AlignmentResult,
) -> int:
    """
    Insert a single span and its notes into the database.

    Args:
        cursor: Database cursor
        session_id: The parent session ID
        span: Span data dictionary or AlignmentResult object

    Returns:
        The new span ID
    """
    if isinstance(span, AlignmentResult):
        # Handle AlignmentResult object
        reference_id = span.ref_id
        span_uuid = span.span_id or str(uuid.uuid4())
        start_note_index = span.perf_start
        end_note_index = span.perf_end
        start_time = span.start_time
        end_time = span.end_time
        ref_title = span.ref_title
        dtw_cost = span.cost

        num_right_notes = span.num_right_notes
        percent_right_notes = span.percent_right_notes
        num_wrong_notes = span.num_wrong_notes
        num_extra_notes = span.num_extra_notes
        num_missed_notes = span.num_missed_notes
        notes_per_second = span.notes_per_second
        avg_absolute_duration_error = span.avg_absolute_duration_error
        avg_absolute_tempo_evenness = span.avg_absolute_tempo_evenness
        avg_absolute_dynamic_jerkiness = span.avg_absolute_dynamic_jerkiness
        togetherness_score = span.togetherness_score
        average_onset_error = span.average_onset_error
        num_notes = span.num_notes
        normalized_dtw_cost = span.normalized_dtw_cost

        detailed_stats_data = span.detailed_stats
        notes = detailed_stats_data.get("notes") or []
    else:
        # Handle dictionary (backward compatibility)
        # Ensure span has UUID
        span = _ensure_span_id(span.copy())

        # Extract span-level data
        reference_id = span.get("ref_id", 0)
        span_uuid = span.get("span_id")
        start_note_index = span.get("start_note_index")
        end_note_index = span.get("end_note_index")
        start_time = span.get("start_time", 0.0)
        end_time = span.get("end_time", 0.0)
        ref_title = _safe_str(span.get("ref_title"), "")
        if not ref_title.strip() and reference_id:
            cursor.execute(
                f"SELECT title FROM {REF_TABLE} WHERE id = ?",
                (reference_id,),
            )
            ref_row = cursor.fetchone()
            if ref_row and ref_row[0]:
                ref_title = _safe_str(ref_row[0], "")

        # Get DTW cost from analysis_results if present
        analysis_results = span.get("analysis_results") or {}
        dtw_cost = analysis_results.get("dtw_cost", span.get("alignment_score", 0.0))

        # Extract new statistics
        num_right_notes = analysis_results.get("num_right_notes", 0)
        percent_right_notes = analysis_results.get("percent_right_notes", 0.0)
        num_wrong_notes = analysis_results.get("num_wrong_notes", 0)
        num_extra_notes = analysis_results.get("num_extra_notes", 0)
        num_missed_notes = analysis_results.get("num_missed_notes", 0)
        notes_per_second = analysis_results.get("notes_per_second", 0.0)
        avg_absolute_duration_error = analysis_results.get(
            "avg_absolute_duration_error", 0.0
        )
        avg_absolute_tempo_evenness = analysis_results.get(
            "avg_absolute_tempo_evenness", 0.0
        )
        avg_absolute_dynamic_jerkiness = analysis_results.get(
            "avg_absolute_dynamic_jerkiness", 0.0
        )
        togetherness_score = analysis_results.get("togetherness_score", 0.0)
        average_onset_error = analysis_results.get("average_onset_error", 0.0)
        num_notes = analysis_results.get("num_notes", 0)
        normalized_dtw_cost = analysis_results.get("normalized_dtw_cost", 0.0)

        # Prepare detailed stats for storage
        detailed_stats_data = {
            "timing_stats": analysis_results.get("timing_stats", {}),
            "dynamics_stats": analysis_results.get("dynamics_stats", {}),
            "evenness_stats": analysis_results.get("evenness_stats", {}),
            "velocity_stats": analysis_results.get("velocity_stats", {}),
            "duration_stats": analysis_results.get("duration_stats", {}),
        }
        notes = analysis_results.get("notes") or span.get("performance_notes") or []

    # Get actual start and end times from notes if available
    if notes and isinstance(notes[0], dict):
        start_time = float(notes[0].get("start_time", 0.0))
        end_time = float(notes[-1].get("end_time", 0.0))
    elif not isinstance(span, AlignmentResult):
        start_time = span.get("start_time", 0.0)
        end_time = span.get("end_time", 0.0)

    # Insert span
    cursor.execute(
        f"""
        INSERT INTO {SPANS_TABLE}
        (session_id, reference_id, span_uuid, start_note_index, end_note_index,
         start_time, end_time, dtw_cost, ref_title,
         num_right_notes, percent_right_notes, num_wrong_notes, num_extra_notes,
         num_missed_notes, notes_per_second, avg_absolute_duration_error,
         avg_absolute_tempo_evenness, avg_absolute_dynamic_jerkiness, togetherness_score, average_onset_error,
         num_notes, normalized_dtw_cost, detailed_stats)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            reference_id,
            span_uuid,
            start_note_index,
            end_note_index,
            start_time,
            end_time,
            dtw_cost,
            ref_title,
            num_right_notes,
            percent_right_notes,
            num_wrong_notes,
            num_extra_notes,
            num_missed_notes,
            notes_per_second,
            avg_absolute_duration_error,
            avg_absolute_tempo_evenness,
            avg_absolute_dynamic_jerkiness,
            togetherness_score,
            average_onset_error,
            num_notes,
            normalized_dtw_cost,
            json.dumps(detailed_stats_data),
        ),
    )
    span_id = cursor.lastrowid

    # Prepare notes for bulk insert
    notes_data = []
    for note in notes:
        if isinstance(note, dict):
            sanitized = _ensure_note_schema(note)
            notes_data.append(
                (
                    span_id,
                    sanitized.get("ref_note_index", -1),
                    sanitized.get("pitch", 0),
                    sanitized.get("start_time", 0.0),
                    sanitized.get("end_time", 0.0),
                    sanitized.get("duration", 0.0),
                    sanitized.get("velocity", 0),
                    sanitized.get("cluster_id", -1),
                    sanitized.get("match_type", "unaligned"),
                    sanitized.get("error_category", "0"),
                    sanitized.get("signed_timing_error", 0.0),
                    sanitized.get("pitch_mismatch_error", 0),
                    sanitized.get("duration_error", 0.0),
                    sanitized.get("tempo_evenness", 0.0),
                    sanitized.get("dynamic_jerkiness", 0.0),
                    sanitized.get("timing_error_category", "0"),
                    sanitized.get("pitch_error_category", "0"),
                    sanitized.get("duration_error_category", "0"),
                    sanitized.get("dynamic_jerkiness_category", "0"),
                    sanitized.get("tempo_evenness_category", "0"),
                    sanitized.get("error_cost", 0.0),
                    sanitized.get("mapped_start_time", 0.0),
                    sanitized.get("previous_time_offset", 0.0),
                    sanitized.get("next_time_offset", 0.0),
                )
            )

    # Bulk insert notes
    if notes_data:
        cursor.executemany(
            f"""
            INSERT INTO {NOTES_TABLE}
            (span_id, ref_note_index, pitch, start_time, end_time, duration, velocity,
             cluster_id, match_type, error_category, signed_timing_error, pitch_mismatch_error,
             duration_error, tempo_evenness, dynamic_jerkiness, timing_error_category,
             pitch_error_category, duration_error_category, dynamic_jerkiness_category,
             tempo_evenness_category, error_cost, mapped_start_time, previous_time_offset,
             next_time_offset)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            notes_data,
        )

    return span_id


def add_practice_session(  # noqa: C901
    timestamp: str,
    filename: str,
    duration: float,
    spans_analysis: list[dict[str, Any]],
    db_path: str = DB_PATH,
    user_score: float = 0.0,
    audio_filepath: str = "",
    session_id: int | None = None,
    session_notes: list | None = None,
) -> int | None:
    """
    Adds a new practice session record with normalized relational storage.

    If session_id is provided, updates that session's spans.
    If a session with the same filename exists, updates it instead of creating a duplicate.

    Args:
        timestamp: ISO format timestamp
        filename: Path to the performance MIDI file
        duration: Total duration in seconds
        spans_analysis: List of span analysis data
        db_path: Path to database file
        user_score: User-provided score
        audio_filepath: Path to recorded audio file
        session_id: Optional existing session ID to update
        session_notes: Optional list of raw session Note objects to store in DB

    Returns:
        Session ID if successful, None otherwise
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")

        # If session_id is provided, update that specific session
        if session_id is not None:
            cursor.execute(
                f"SELECT id FROM {SESSION_TABLE} WHERE id = ?", (session_id,)
            )
            existing = cursor.fetchone()

            if existing:
                logger.info(
                    "Updating existing practice session ID: %s with new data.",
                    session_id,
                )
                # Update session metadata
                cursor.execute(
                    f"UPDATE {SESSION_TABLE} SET duration = ?, timestamp = ?, filename = ? WHERE id = ?",
                    (duration, timestamp, filename, session_id),
                )
                # Delete old spans (cascade deletes notes)
                cursor.execute(
                    f"DELETE FROM {SPANS_TABLE} WHERE session_id = ?",
                    (session_id,),
                )
                # Store session notes if provided
                if session_notes:
                    _store_session_notes(cursor, session_id, session_notes)
                # Insert new spans and notes
                for span in spans_analysis:
                    _insert_span_and_notes(cursor, session_id, span)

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
                "Practice session with filename '%s' already exists in DB with ID: %s. Updating.",
                filename,
                existing_id,
            )
            # Update session metadata
            cursor.execute(
                f"UPDATE {SESSION_TABLE} SET duration = ?, timestamp = ? WHERE id = ?",
                (duration, timestamp, existing_id),
            )
            # Delete old spans (cascade deletes notes)
            cursor.execute(
                f"DELETE FROM {SPANS_TABLE} WHERE session_id = ?",
                (existing_id,),
            )
            # Store session notes if provided
            if session_notes:
                _store_session_notes(cursor, existing_id, session_notes)
            # Insert new spans and notes
            for span in spans_analysis:
                _insert_span_and_notes(cursor, existing_id, span)

            conn.commit()
            logger.info("Updated practice session: ID %s", existing_id)
            return existing_id

        # Insert new session
        cursor.execute(
            f"""
            INSERT INTO {SESSION_TABLE} (timestamp, filename, duration, user_score, audio_filepath)
            VALUES (?, ?, ?, ?, ?)
            """,
            (timestamp, filename, duration, user_score, audio_filepath),
        )
        new_session_id = cursor.lastrowid

        # Store session notes if provided
        if session_notes:
            _store_session_notes(cursor, new_session_id, session_notes)

        # Insert spans and notes
        for span in spans_analysis:
            _insert_span_and_notes(cursor, new_session_id, span)

        conn.commit()
        logger.info("Added new practice session: ID %s", new_session_id)
        return new_session_id

    except sqlite3.IntegrityError as e:
        logger.warning(
            "Integrity error adding session '%s': %s",
            filename,
            e,
        )
        if conn:
            conn.rollback()
        return None
    except sqlite3.Error as e:
        logger.error("Error adding practice session: %s", e)
        if conn:
            conn.rollback()
        return None
    finally:
        if conn:
            conn.close()


def _safe_str(value: object, default: str = "") -> str:
    """Safely convert a value to string, handling bytes from SQLite."""
    if value is None:
        return default
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            # If UTF-8 fails, try latin-1 which accepts any byte
            return value.decode("latin-1")
    return str(value)


def _safe_float(value: object, default: float = 0.0) -> float:
    """Safely convert a value to float."""
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def _safe_int(value: object, default: int = 0) -> int:
    """Safely convert a value to int."""
    if value is None:
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _reconstruct_spans_from_db(
    cursor: sqlite3.Cursor, session_id: int
) -> list[dict[str, Any]]:
    """
    Reconstruct spans and notes structure from normalized tables.

    Args:
        cursor: Database cursor
        session_id: The session ID to fetch spans for

    Returns:
        List of span dictionaries with analysis_results containing notes
    """
    # Fetch all spans for this session
    cursor.execute(
        f"""
        SELECT id, reference_id, span_uuid, start_note_index, end_note_index,
               start_time, end_time, dtw_cost, ref_title,
               num_right_notes, percent_right_notes, num_wrong_notes, num_extra_notes,
               num_missed_notes, notes_per_second, avg_absolute_duration_error,
               avg_absolute_tempo_evenness, avg_absolute_dynamic_jerkiness, togetherness_score, average_onset_error,
               num_notes, normalized_dtw_cost, detailed_stats
        FROM {SPANS_TABLE}
        WHERE session_id = ?
        ORDER BY start_time
        """,
        (session_id,),
    )

    # Use column names for robustness
    span_columns = [col[0] for col in cursor.description]
    span_rows = cursor.fetchall()

    ref_title_map: dict[int, str] = {}
    cursor.execute(f"SELECT id, title FROM {REF_TABLE}")
    for ref_id, title in cursor.fetchall():
        ref_title_map[_safe_int(ref_id, 0)] = _safe_str(title, "")

    spans = []
    for span_row in span_rows:
        row_dict = dict(zip(span_columns, span_row, strict=False))
        span_id_db = row_dict["id"]

        # Fetch all notes for this span
        cursor.execute(
            f"""
            SELECT ref_note_index, pitch, start_time, end_time, duration, velocity,
                   cluster_id, match_type, error_category, signed_timing_error, pitch_mismatch_error,
                   duration_error, tempo_evenness, dynamic_jerkiness, timing_error_category,
                   pitch_error_category, duration_error_category, dynamic_jerkiness_category,
                   tempo_evenness_category, error_cost, mapped_start_time, previous_time_offset,
                   next_time_offset
            FROM {NOTES_TABLE}
            WHERE span_id = ?
            ORDER BY start_time
            """,
            (span_id_db,),
        )

        note_columns = [col[0] for col in cursor.description]
        note_rows = cursor.fetchall()

        # Build notes list with safe type conversions
        notes = []
        for note_row in note_rows:
            nr = dict(zip(note_columns, note_row, strict=False))
            notes.append(
                {
                    "ref_note_index": _safe_int(nr.get("ref_note_index"), -1),
                    "pitch": _safe_int(nr.get("pitch"), 0),
                    "start_time": _safe_float(nr.get("start_time"), 0.0),
                    "end_time": _safe_float(nr.get("end_time"), 0.0),
                    "duration": _safe_float(nr.get("duration"), 0.0),
                    "velocity": _safe_int(nr.get("velocity"), 0),
                    "cluster_id": _safe_int(nr.get("cluster_id"), -1),
                    "match_type": _safe_str(nr.get("match_type"), "unaligned"),
                    "error_category": _safe_str(nr.get("error_category"), "0"),
                    "signed_timing_error": _safe_float(
                        nr.get("signed_timing_error"), 0.0
                    ),
                    "pitch_mismatch_error": _safe_int(
                        nr.get("pitch_mismatch_error"), 0
                    ),
                    "duration_error": _safe_float(nr.get("duration_error"), 0.0),
                    "tempo_evenness": _safe_float(nr.get("tempo_evenness"), 0.0),
                    "dynamic_jerkiness": _safe_float(nr.get("dynamic_jerkiness"), 0.0),
                    "timing_error_category": _safe_str(
                        nr.get("timing_error_category"), "0"
                    ),
                    "pitch_error_category": _safe_str(
                        nr.get("pitch_error_category"), "0"
                    ),
                    "duration_error_category": _safe_str(
                        nr.get("duration_error_category"), "0"
                    ),
                    "dynamic_jerkiness_category": _safe_str(
                        nr.get("dynamic_jerkiness_category"), "0"
                    ),
                    "tempo_evenness_category": _safe_str(
                        nr.get("tempo_evenness_category"), "0"
                    ),
                    "error_cost": _safe_float(nr.get("error_cost"), 0.0),
                    "mapped_start_time": _safe_float(nr.get("mapped_start_time"), 0.0),
                    "previous_time_offset": _safe_float(
                        nr.get("previous_time_offset"), 0.0
                    ),
                    "next_time_offset": _safe_float(nr.get("next_time_offset"), 0.0),
                }
            )

        # Count match types for summary
        matched_count = sum(1 for n in notes if n.get("match_type") == "matched")
        missed_count = sum(1 for n in notes if n.get("match_type") == "missed")
        additional_count = sum(1 for n in notes if n.get("match_type") == "additional")

        # For backward compatibility, if num_notes is 0, calculate from notes list
        num_notes_val = _safe_int(row_dict.get("num_notes"), 0)
        dtw_cost_val = _safe_float(row_dict.get("dtw_cost"), 0.0)
        if num_notes_val == 0 and len(notes) > 0:
            num_notes_val = len(notes)

        normalized_dtw_cost_val = _safe_float(row_dict.get("normalized_dtw_cost"), 0.0)
        if normalized_dtw_cost_val == 0.0 and num_notes_val > 0:
            normalized_dtw_cost_val = dtw_cost_val / num_notes_val

        # Parse detailed stats if present
        detailed_stats = {}
        if row_dict.get("detailed_stats"):
            try:
                detailed_stats = json.loads(row_dict["detailed_stats"])
            except (json.JSONDecodeError, TypeError):
                detailed_stats = {}

        ref_id = _safe_int(row_dict.get("reference_id"), 0)
        raw_ref_title = _safe_str(row_dict.get("ref_title"), "")
        resolved_ref_title = (
            raw_ref_title
            if raw_ref_title.strip()
            else _safe_str(ref_title_map.get(ref_id), "")
        )

        # Build span dictionary with analysis_results structure for API compatibility
        span_obj = AlignmentResult(
            cost=dtw_cost_val,
            path=[],  # Path is not stored in DB currently
            perf_start=_safe_int(row_dict.get("start_note_index")),
            perf_end=_safe_int(row_dict.get("end_note_index")),
            ref_id=ref_id,
            ref_title=resolved_ref_title,
            span_id=_safe_str(row_dict.get("span_uuid"), ""),
            num_right_notes=_safe_int(row_dict.get("num_right_notes"), 0),
            percent_right_notes=_safe_float(row_dict.get("percent_right_notes"), 0.0),
            num_wrong_notes=_safe_int(row_dict.get("num_wrong_notes"), 0),
            num_extra_notes=_safe_int(row_dict.get("num_extra_notes"), 0),
            num_missed_notes=_safe_int(row_dict.get("num_missed_notes"), 0),
            notes_per_second=_safe_float(row_dict.get("notes_per_second"), 0.0),
            avg_absolute_duration_error=_safe_float(
                row_dict.get("avg_absolute_duration_error"), 0.0
            ),
            avg_absolute_tempo_evenness=_safe_float(
                row_dict.get("avg_absolute_tempo_evenness"), 0.0
            ),
            avg_absolute_dynamic_jerkiness=_safe_float(
                row_dict.get("avg_absolute_dynamic_jerkiness"), 0.0
            ),
            togetherness_score=_safe_float(row_dict.get("togetherness_score"), 0.0),
            average_onset_error=_safe_float(row_dict.get("average_onset_error"), 0.0),
            num_notes=num_notes_val,
            normalized_dtw_cost=normalized_dtw_cost_val,
            detailed_stats=detailed_stats,
        )

        # Add notes to detailed_stats for compatibility with existing code that expects them in analysis_results
        span_obj.detailed_stats["notes"] = notes
        span_obj.detailed_stats["reference_notes"] = []

        # For backward compatibility with code expecting a dictionary
        span_dict = {
            "span_id": span_obj.span_id,
            "ref_id": span_obj.ref_id,
            "ref_title": span_obj.ref_title,
            "start_note_index": span_obj.perf_start,
            "end_note_index": span_obj.perf_end,
            "start_time": _safe_float(row_dict.get("start_time"), 0.0),
            "end_time": _safe_float(row_dict.get("end_time"), 0.0),
            "alignment_result": span_obj,  # Include the object itself
            "analysis_results": {
                "dtw_cost": dtw_cost_val,
                "avg_tempo_ratio": 1.0,
                "matched_count": matched_count,
                "missed_count": missed_count,
                "additional_count": additional_count,
                "num_right_notes": span_obj.num_right_notes,
                "percent_right_notes": span_obj.percent_right_notes,
                "num_wrong_notes": span_obj.num_wrong_notes,
                "num_extra_notes": span_obj.num_extra_notes,
                "num_missed_notes": span_obj.num_missed_notes,
                "notes_per_second": span_obj.notes_per_second,
                "avg_absolute_duration_error": span_obj.avg_absolute_duration_error,
                "avg_absolute_tempo_evenness": span_obj.avg_absolute_tempo_evenness,
                "avg_absolute_dynamic_jerkiness": span_obj.avg_absolute_dynamic_jerkiness,
                "togetherness_score": span_obj.togetherness_score,
                "average_onset_error": span_obj.average_onset_error,
                "num_notes": num_notes_val,
                "normalized_dtw_cost": normalized_dtw_cost_val,
                "timing_stats": detailed_stats.get("timing_stats", {}),
                "dynamics_stats": detailed_stats.get("dynamics_stats", {}),
                "evenness_stats": detailed_stats.get("evenness_stats", {}),
                "velocity_stats": detailed_stats.get("velocity_stats", {}),
                "duration_stats": detailed_stats.get("duration_stats", {}),
                "notes": notes,
                "reference_notes": [],
            },
        }
        spans.append(span_dict)

    return spans


def get_session_by_filename(filename: str, db_path: str = DB_PATH) -> dict | None:
    """
    Retrieves a practice session by filename (checks by basename to handle different paths).
    Returns the session data with spans reconstructed from normalized tables.
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Get basename for comparison
        filename_basename = os.path.basename(filename)

        # Check for exact filename match first
        cursor.execute(
            f"SELECT id, timestamp, filename, duration, user_score, audio_filepath FROM {SESSION_TABLE} WHERE filename = ?",
            (filename,),
        )
        row = cursor.fetchone()

        # If not found, check by basename
        if not row:
            cursor.execute(
                f"SELECT id, timestamp, filename, duration, user_score, audio_filepath FROM {SESSION_TABLE}",
            )
            all_rows = cursor.fetchall()
            for r in all_rows:
                stored_filename = _safe_str(r[2], "")  # filename is at index 2
                if os.path.basename(stored_filename) == filename_basename:
                    row = r
                    break

        if not row:
            return None

        session_id = _safe_int(row[0])
        # Use safe conversions for all fields
        session_data = {
            "id": session_id,
            "timestamp": _safe_str(row[1], ""),
            "filename": _safe_str(row[2], ""),
            "duration": _safe_float(row[3], 0.0),
            "user_score": _safe_float(row[4], 0.0),
            "audio_filepath": _safe_str(row[5], ""),
        }

        # Reconstruct spans from normalized tables
        session_data["spans"] = _reconstruct_spans_from_db(cursor, session_id)

        return session_data

    except sqlite3.Error as e:
        logger.error(f"Error retrieving session by filename: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_session_by_id(session_id: int, db_path: str = DB_PATH) -> dict | None:
    """
    Retrieves a single practice session record with spans reconstructed from normalized tables.

    Args:
        session_id: The session ID to retrieve
        db_path: Path to database file

    Returns:
        Session dictionary with spans array, or None if not found
    """
    abs_db_path = os.path.abspath(db_path)
    logger.info(f"=== GET_SESSION_BY_ID (session {session_id}) ===")
    logger.info(f"Database path: {abs_db_path}")

    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute(
            f"SELECT id, timestamp, filename, duration, user_score, audio_filepath FROM {SESSION_TABLE} WHERE id = ?",
            (session_id,),
        )
        row = cursor.fetchone()

        if not row:
            return None

        # Use safe conversions for all fields to handle potential bytes from SQLite
        session_data = {
            "id": _safe_int(row[0]),
            "timestamp": _safe_str(row[1], ""),
            "filename": _safe_str(row[2], ""),
            "duration": _safe_float(row[3], 0.0),
            "user_score": _safe_float(row[4], 0.0),
            "audio_filepath": _safe_str(row[5], ""),
        }

        # Reconstruct spans from normalized tables
        session_data["spans"] = _reconstruct_spans_from_db(cursor, session_id)

        # Log first span for debugging
        if session_data["spans"]:
            first_span = session_data["spans"][0]
            logger.info(
                f"GET - First span: start={first_span.get('start_time')}, end={first_span.get('end_time')}"
            )

        # #region agent log
        try:
            spans = session_data.get("spans") or []
            fs = spans[0] if spans else {}
            far = fs.get("analysis_results") if isinstance(fs, dict) else {}
            fn = far.get("notes") if isinstance(far, dict) else None
            with open("/mnt/d/audio/ppa/.cursor/debug-fea3ee.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(
                    json.dumps(
                        {
                            "sessionId": "fea3ee",
                            "runId": "pre-fix",
                            "hypothesisId": "B",
                            "location": "db_manager.get_session_by_id:response",
                            "message": "session GET first span stats",
                            "data": {
                                "session_id": session_id,
                                "span_count": len(spans),
                                "num_notes_field": far.get("num_notes")
                                if isinstance(far, dict)
                                else None,
                                "percent_right": far.get("percent_right_notes")
                                if isinstance(far, dict)
                                else None,
                                "notes_list_len": len(fn) if isinstance(fn, list) else None,
                            },
                            "timestamp": int(__import__("time").time() * 1000),
                        }
                    )
                    + "\n"
                )
        except OSError:
            pass
        # #endregion

        return session_data

    except sqlite3.Error as e:
        logger.error(f"Error retrieving session: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_session_span_by_index(  # noqa: C901
    session_id: int,
    span_index: int,
    db_path: str = DB_PATH,
) -> dict[str, Any] | None:
    """
    Retrieve a single span by its 0-based index within a session.

    This avoids reconstructing all spans/notes when only one performance
    visualization payload is needed.
    """
    if span_index < 0:
        return None

    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Verify session exists first
        cursor.execute(
            f"SELECT id FROM {SESSION_TABLE} WHERE id = ?",
            (session_id,),
        )
        if not cursor.fetchone():
            return None

        # Fetch only the requested span in session order
        cursor.execute(
            f"""
            SELECT id, reference_id, span_uuid, start_note_index, end_note_index,
                   start_time, end_time, dtw_cost, ref_title,
                   num_right_notes, percent_right_notes, num_wrong_notes, num_extra_notes,
                   num_missed_notes, notes_per_second, avg_absolute_duration_error,
                   avg_absolute_tempo_evenness, avg_absolute_dynamic_jerkiness, togetherness_score, average_onset_error,
                   num_notes, normalized_dtw_cost, detailed_stats
            FROM {SPANS_TABLE}
            WHERE session_id = ?
            ORDER BY start_time
            LIMIT 1 OFFSET ?
            """,
            (session_id, span_index),
        )
        span_row = cursor.fetchone()
        if not span_row:
            return None

        span_columns = [col[0] for col in cursor.description]
        row_dict = dict(zip(span_columns, span_row, strict=False))
        span_id_db = row_dict["id"]

        cursor.execute(
            f"""
            SELECT ref_note_index, pitch, start_time, end_time, duration, velocity,
                   cluster_id, match_type, error_category, signed_timing_error, pitch_mismatch_error,
                   duration_error, tempo_evenness, dynamic_jerkiness, timing_error_category,
                   pitch_error_category, duration_error_category, dynamic_jerkiness_category,
                   tempo_evenness_category, error_cost, mapped_start_time, previous_time_offset,
                   next_time_offset
            FROM {NOTES_TABLE}
            WHERE span_id = ?
            ORDER BY start_time
            """,
            (span_id_db,),
        )

        note_columns = [col[0] for col in cursor.description]
        note_rows = cursor.fetchall()
        notes: list[dict[str, Any]] = []
        for note_row in note_rows:
            nr = dict(zip(note_columns, note_row, strict=False))
            notes.append(
                {
                    "ref_note_index": _safe_int(nr.get("ref_note_index"), -1),
                    "pitch": _safe_int(nr.get("pitch"), 0),
                    "start_time": _safe_float(nr.get("start_time"), 0.0),
                    "end_time": _safe_float(nr.get("end_time"), 0.0),
                    "duration": _safe_float(nr.get("duration"), 0.0),
                    "velocity": _safe_int(nr.get("velocity"), 0),
                    "cluster_id": _safe_int(nr.get("cluster_id"), -1),
                    "match_type": _safe_str(nr.get("match_type"), "unaligned"),
                    "error_category": _safe_str(nr.get("error_category"), "0"),
                    "signed_timing_error": _safe_float(
                        nr.get("signed_timing_error"), 0.0
                    ),
                    "pitch_mismatch_error": _safe_int(
                        nr.get("pitch_mismatch_error"), 0
                    ),
                    "duration_error": _safe_float(nr.get("duration_error"), 0.0),
                    "tempo_evenness": _safe_float(nr.get("tempo_evenness"), 0.0),
                    "dynamic_jerkiness": _safe_float(nr.get("dynamic_jerkiness"), 0.0),
                    "timing_error_category": _safe_str(
                        nr.get("timing_error_category"), "0"
                    ),
                    "pitch_error_category": _safe_str(
                        nr.get("pitch_error_category"), "0"
                    ),
                    "duration_error_category": _safe_str(
                        nr.get("duration_error_category"), "0"
                    ),
                    "dynamic_jerkiness_category": _safe_str(
                        nr.get("dynamic_jerkiness_category"), "0"
                    ),
                    "tempo_evenness_category": _safe_str(
                        nr.get("tempo_evenness_category"), "0"
                    ),
                    "error_cost": _safe_float(nr.get("error_cost"), 0.0),
                    "mapped_start_time": _safe_float(nr.get("mapped_start_time"), 0.0),
                    "previous_time_offset": _safe_float(
                        nr.get("previous_time_offset"), 0.0
                    ),
                    "next_time_offset": _safe_float(nr.get("next_time_offset"), 0.0),
                }
            )

        matched_count = sum(1 for n in notes if n.get("match_type") == "matched")
        missed_count = sum(1 for n in notes if n.get("match_type") == "missed")
        additional_count = sum(1 for n in notes if n.get("match_type") == "additional")

        num_notes_val = _safe_int(row_dict.get("num_notes"), 0)
        dtw_cost_val = _safe_float(row_dict.get("dtw_cost"), 0.0)
        if num_notes_val == 0 and notes:
            num_notes_val = len(notes)

        normalized_dtw_cost_val = _safe_float(row_dict.get("normalized_dtw_cost"), 0.0)
        if normalized_dtw_cost_val == 0.0 and num_notes_val > 0:
            normalized_dtw_cost_val = dtw_cost_val / num_notes_val

        detailed_stats = {}
        if row_dict.get("detailed_stats"):
            try:
                detailed_stats = json.loads(row_dict["detailed_stats"])
            except (json.JSONDecodeError, TypeError):
                detailed_stats = {}

        return {
            "span_id": _safe_str(row_dict.get("span_uuid"), ""),
            "ref_id": _safe_int(row_dict.get("reference_id"), 0),
            "ref_title": _safe_str(row_dict.get("ref_title"), ""),
            "start_note_index": _safe_int(row_dict.get("start_note_index")),
            "end_note_index": _safe_int(row_dict.get("end_note_index")),
            "start_time": _safe_float(row_dict.get("start_time"), 0.0),
            "end_time": _safe_float(row_dict.get("end_time"), 0.0),
            "analysis_results": {
                "dtw_cost": dtw_cost_val,
                "avg_tempo_ratio": 1.0,
                "matched_count": matched_count,
                "missed_count": missed_count,
                "additional_count": additional_count,
                "num_right_notes": _safe_int(row_dict.get("num_right_notes"), 0),
                "percent_right_notes": _safe_float(
                    row_dict.get("percent_right_notes"), 0.0
                ),
                "num_wrong_notes": _safe_int(row_dict.get("num_wrong_notes"), 0),
                "num_extra_notes": _safe_int(row_dict.get("num_extra_notes"), 0),
                "num_missed_notes": _safe_int(row_dict.get("num_missed_notes"), 0),
                "notes_per_second": _safe_float(row_dict.get("notes_per_second"), 0.0),
                "avg_absolute_duration_error": _safe_float(
                    row_dict.get("avg_absolute_duration_error"), 0.0
                ),
                "avg_absolute_tempo_evenness": _safe_float(
                    row_dict.get("avg_absolute_tempo_evenness"), 0.0
                ),
                "avg_absolute_dynamic_jerkiness": _safe_float(
                    row_dict.get("avg_absolute_dynamic_jerkiness"), 0.0
                ),
                "togetherness_score": _safe_float(
                    row_dict.get("togetherness_score"), 0.0
                ),
                "average_onset_error": _safe_float(
                    row_dict.get("average_onset_error"), 0.0
                ),
                "num_notes": num_notes_val,
                "normalized_dtw_cost": normalized_dtw_cost_val,
                "timing_stats": detailed_stats.get("timing_stats", {}),
                "dynamics_stats": detailed_stats.get("dynamics_stats", {}),
                "evenness_stats": detailed_stats.get("evenness_stats", {}),
                "velocity_stats": detailed_stats.get("velocity_stats", {}),
                "duration_stats": detailed_stats.get("duration_stats", {}),
                "notes": notes,
                "reference_notes": [],
            },
        }
    except sqlite3.Error as e:
        logger.error("Error retrieving session span by index: %s", e)
        return None
    finally:
        if conn:
            conn.close()


def update_session_spans(
    session_id: int,
    spans_analysis: list[dict[str, Any]],
    db_path: str = DB_PATH,
) -> bool:
    """
    Updates the spans for an existing practice session using normalized relational storage.
    Deletes existing spans/notes and inserts new ones in a single transaction.

    Args:
        session_id: The session ID to update
        spans_analysis: Updated list of span analysis data
        db_path: Path to database file

    Returns:
        True if update was successful, False otherwise
    """
    abs_db_path = os.path.abspath(db_path)
    logger.info("=== UPDATE_SESSION_SPANS ===")
    logger.info(f"Database path: {abs_db_path}")
    logger.info(f"Database exists: {os.path.exists(abs_db_path)}")

    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")

        # Check if session exists
        cursor.execute(f"SELECT id FROM {SESSION_TABLE} WHERE id = ?", (session_id,))
        existing = cursor.fetchone()
        if not existing:
            logger.warning(f"Session {session_id} not found for update")
            return False

        # Log what we're about to save
        if spans_analysis:
            first_new_span = spans_analysis[0]
            logger.info(
                f"SAVING - First span: start={first_new_span.get('start_time')}, end={first_new_span.get('end_time')}"
            )

        logger.info(f"Updating session {session_id} with {len(spans_analysis)} spans")

        # #region agent log
        try:
            _s0 = spans_analysis[0] if spans_analysis else {}
            _ar = _s0.get("analysis_results") if isinstance(_s0, dict) else None
            with open("/mnt/d/audio/ppa/.cursor/debug-fea3ee.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(
                    json.dumps(
                        {
                            "sessionId": "fea3ee",
                            "runId": "pre-fix",
                            "hypothesisId": "A",
                            "location": "db_manager.update_session_spans:before_delete",
                            "message": "PUT spans payload (first span)",
                            "data": {
                                "session_id": session_id,
                                "span_count": len(spans_analysis),
                                "first_keys": sorted(_s0.keys())
                                if isinstance(_s0, dict)
                                else [],
                                "has_analysis_results": bool(_ar),
                                "first_notes_len": len((_ar or {}).get("notes") or [])
                                if isinstance(_ar, dict)
                                else 0,
                            },
                            "timestamp": int(__import__("time").time() * 1000),
                        }
                    )
                    + "\n"
                )
        except OSError:
            pass
        # #endregion

        existing_spans = _reconstruct_spans_from_db(cursor, session_id)
        by_span_id: dict[str, dict[str, Any]] = {
            str(s["span_id"]): s for s in existing_spans if s.get("span_id")
        }
        merged_spans: list[dict[str, Any]] = []
        for span in spans_analysis:
            span = _ensure_span_id(dict(span))
            sid = str(span.get("span_id") or "")
            if sid and sid in by_span_id:
                merged_spans.append(_merge_span_update(by_span_id[sid], span))
            else:
                merged_spans.append(span)

        # #region agent log
        try:
            _m0 = merged_spans[0] if merged_spans else {}
            _mar = _m0.get("analysis_results") if isinstance(_m0, dict) else None
            with open("/mnt/d/audio/ppa/.cursor/debug-fea3ee.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(
                    json.dumps(
                        {
                            "sessionId": "fea3ee",
                            "runId": "post-fix",
                            "hypothesisId": "A",
                            "location": "db_manager.update_session_spans:after_merge",
                            "message": "merged first span note stats",
                            "data": {
                                "session_id": session_id,
                                "first_notes_len": len((_mar or {}).get("notes") or [])
                                if isinstance(_mar, dict)
                                else 0,
                                "num_notes": _mar.get("num_notes")
                                if isinstance(_mar, dict)
                                else None,
                            },
                            "timestamp": int(__import__("time").time() * 1000),
                        }
                    )
                    + "\n"
                )
        except OSError:
            pass
        # #endregion

        # Delete old spans (cascade deletes notes due to foreign key)
        cursor.execute(
            f"DELETE FROM {SPANS_TABLE} WHERE session_id = ?",
            (session_id,),
        )
        deleted_count = cursor.rowcount
        logger.info(f"Deleted {deleted_count} old spans")

        # Insert new spans and notes
        for span in merged_spans:
            _insert_span_and_notes(cursor, session_id, span)

        conn.commit()
        logger.info(f"Committed transaction for session {session_id}")

        # Verify by counting new spans
        cursor.execute(
            f"SELECT COUNT(*) FROM {SPANS_TABLE} WHERE session_id = ?",
            (session_id,),
        )
        span_count = cursor.fetchone()[0]
        logger.info(f"Verified: Session {session_id} now has {span_count} spans")

        return True

    except sqlite3.Error as e:
        logger.error(f"Error updating session spans: {e}")
        if conn:
            conn.rollback()
        return False
    finally:
        if conn:
            conn.close()


def get_all_sessions(db_path: str = DB_PATH) -> list[dict]:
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

        for row in rows:
            # Use safe conversions for all fields
            session_id = _safe_int(row[0])
            timestamp = _safe_str(row[1], "")
            filename = _safe_str(row[2], "")
            duration = _safe_float(row[3], 0.0)
            user_score = _safe_float(row[4], 0.0)
            audio_filepath = _safe_str(row[5], "")

            # Extract title from filename (basename without extension)
            title = os.path.basename(filename)
            if title.endswith(".mid"):
                title = title[:-4]

            # Format for frontend
            session_info = {
                "id": session_id,
                "title": title,
                "date": timestamp.split("T")[0]
                if "T" in timestamp
                else timestamp[:10]
                if len(timestamp) >= 10
                else timestamp,
                "status": "Analyzed",  # Default status,
                "duration": duration,
                "user_score": user_score,
                "audio_filepath": audio_filepath,
            }
            sessions.append(session_info)

        return sessions
    except sqlite3.Error as e:
        logger.info("Error retrieving sessions: %s", e)
        return []
    finally:
        if conn:
            conn.close()


# --- Statistics Functions (NEW) ---


def get_note_statistics(
    reference_id: int,
    ref_note_index: int,
    db_path: str = DB_PATH,
) -> dict[str, Any] | None:
    """
    Get aggregate statistics for a specific note across all practice sessions.

    This enables efficient SQL-based aggregation without loading JSON blobs.

    Args:
        reference_id: The reference MIDI ID
        ref_note_index: The note index within the reference (e.g., note #339)
        db_path: Path to database file

    Returns:
        Dictionary with aggregate statistics, or None if no data found:
        {
            "reference_id": int,
            "ref_note_index": int,
            "times_played": int,
            "avg_timing_error": float,
            "min_timing_error": float,
            "max_timing_error": float,
            "std_timing_error": float,
            "avg_duration_error": float,
            "avg_pitch_mismatch": float,
            "avg_error_cost": float,
            "match_type_counts": {"matched": int, "missed": int, "additional": int, ...}
        }
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Main aggregation query
        cursor.execute(
            f"""
            SELECT
                COUNT(pn.id) as times_played,
                AVG(pn.signed_timing_error) as avg_timing_error,
                MIN(pn.signed_timing_error) as min_timing_error,
                MAX(pn.signed_timing_error) as max_timing_error,
                AVG(pn.duration_error) as avg_duration_error,
                AVG(pn.pitch_mismatch_error) as avg_pitch_mismatch,
                AVG(pn.error_cost) as avg_error_cost
            FROM {NOTES_TABLE} pn
            JOIN {SPANS_TABLE} ps ON pn.span_id = ps.id
            WHERE ps.reference_id = ? AND pn.ref_note_index = ?
            """,
            (reference_id, ref_note_index),
        )
        row = cursor.fetchone()

        if not row or row[0] == 0:
            return None

        times_played = row[0]

        # Calculate standard deviation for timing error
        cursor.execute(
            f"""
            SELECT
                SUM((pn.signed_timing_error - ?) * (pn.signed_timing_error - ?)) / ?
            FROM {NOTES_TABLE} pn
            JOIN {SPANS_TABLE} ps ON pn.span_id = ps.id
            WHERE ps.reference_id = ? AND pn.ref_note_index = ?
            """,
            (row[1], row[1], times_played, reference_id, ref_note_index),
        )
        variance_row = cursor.fetchone()
        std_timing_error = (
            (variance_row[0] ** 0.5) if variance_row and variance_row[0] else 0.0
        )

        # Get match type distribution
        cursor.execute(
            f"""
            SELECT pn.match_type, COUNT(*) as count
            FROM {NOTES_TABLE} pn
            JOIN {SPANS_TABLE} ps ON pn.span_id = ps.id
            WHERE ps.reference_id = ? AND pn.ref_note_index = ?
            GROUP BY pn.match_type
            """,
            (reference_id, ref_note_index),
        )
        match_type_rows = cursor.fetchall()
        match_type_counts = {match_type: count for match_type, count in match_type_rows}

        return {
            "reference_id": reference_id,
            "ref_note_index": ref_note_index,
            "times_played": times_played,
            "avg_timing_error": row[1] if row[1] is not None else 0.0,
            "min_timing_error": row[2] if row[2] is not None else 0.0,
            "max_timing_error": row[3] if row[3] is not None else 0.0,
            "std_timing_error": std_timing_error,
            "avg_duration_error": row[4] if row[4] is not None else 0.0,
            "avg_pitch_mismatch": row[5] if row[5] is not None else 0.0,
            "avg_error_cost": row[6] if row[6] is not None else 0.0,
            "match_type_counts": match_type_counts,
        }

    except sqlite3.Error as e:
        logger.error(f"Error getting note statistics: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_reference_statistics(
    reference_id: int,
    db_path: str = DB_PATH,
) -> dict[str, Any] | None:
    """
    Get aggregate statistics for an entire reference piece across all practice sessions.

    Args:
        reference_id: The reference MIDI ID
        db_path: Path to database file

    Returns:
        Dictionary with aggregate statistics for the entire piece:
        {
            "reference_id": int,
            "total_practice_sessions": int,
            "total_spans": int,
            "total_notes_played": int,
            "avg_timing_error": float,
            "avg_duration_error": float,
            "avg_dtw_cost": float,
            "avg_accuracy": float,
            "avg_notes_per_second": float,
            "avg_normalized_dtw_cost": float,
            "avg_onset_error": float,
            "avg_togetherness_score": float,
            "problematic_notes": [{"ref_note_index": int, "avg_error": float}, ...]
        }
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Overall statistics
        cursor.execute(
            f"""
            WITH note_counts AS (
                SELECT span_id, COUNT(*) AS note_count
                FROM {NOTES_TABLE}
                GROUP BY span_id
            )
            SELECT
                COUNT(DISTINCT ps.session_id) as total_sessions,
                COUNT(DISTINCT ps.id) as total_spans,
                COUNT(pn.id) as total_notes,
                AVG(pn.signed_timing_error) as avg_timing_error,
                AVG(pn.duration_error) as avg_duration_error,
                AVG(ps.dtw_cost) as avg_dtw_cost,
                AVG(ps.percent_right_notes) as avg_accuracy,
                AVG(ps.notes_per_second) as avg_notes_per_second,
                /* Backfill normalized cost when the stored column is zero/NULL */
                AVG(
                    CASE
                        WHEN ps.normalized_dtw_cost IS NOT NULL AND ps.normalized_dtw_cost != 0
                            THEN ps.normalized_dtw_cost
                        WHEN ps.num_notes IS NOT NULL AND ps.num_notes != 0
                            THEN ps.dtw_cost / NULLIF(ps.num_notes, 0)
                        WHEN nc.note_count IS NOT NULL AND nc.note_count != 0
                            THEN ps.dtw_cost / NULLIF(nc.note_count, 0)
                        ELSE 0
                    END
                ) as avg_normalized_dtw_cost,
                AVG(ps.average_onset_error) as avg_onset_error,
                AVG(ps.togetherness_score) as avg_togetherness_score
            FROM {SPANS_TABLE} ps
            LEFT JOIN {NOTES_TABLE} pn ON pn.span_id = ps.id
            LEFT JOIN note_counts nc ON nc.span_id = ps.id
            WHERE ps.reference_id = ?
            """,
            (reference_id,),
        )
        row = cursor.fetchone()

        if not row or row[0] == 0:
            return None

        # Find problematic notes (highest average error cost)
        cursor.execute(
            f"""
            SELECT
                pn.ref_note_index,
                AVG(pn.error_cost) as avg_error,
                COUNT(*) as times_played
            FROM {NOTES_TABLE} pn
            JOIN {SPANS_TABLE} ps ON pn.span_id = ps.id
            WHERE ps.reference_id = ? AND pn.ref_note_index >= 0
            GROUP BY pn.ref_note_index
            HAVING COUNT(*) >= 2
            ORDER BY avg_error DESC
            LIMIT 10
            """,
            (reference_id,),
        )
        problematic_rows = cursor.fetchall()
        problematic_notes = [
            {"ref_note_index": r[0], "avg_error": r[1], "times_played": r[2]}
            for r in problematic_rows
        ]

        return {
            "reference_id": reference_id,
            "total_practice_sessions": row[0],
            "total_spans": row[1],
            "total_notes_played": row[2] if row[2] else 0,
            "avg_timing_error": row[3] if row[3] is not None else 0.0,
            "avg_duration_error": row[4] if row[4] is not None else 0.0,
            "avg_dtw_cost": row[5] if row[5] is not None else 0.0,
            "avg_accuracy": row[6] if row[6] is not None else 0.0,
            "avg_notes_per_second": row[7] if row[7] is not None else 0.0,
            "avg_normalized_dtw_cost": row[8] if row[8] is not None else 0.0,
            "avg_onset_error": row[9] if row[9] is not None else 0.0,
            "avg_togetherness_score": row[10] if row[10] is not None else 0.0,
            "problematic_notes": problematic_notes,
        }

    except sqlite3.Error as e:
        logger.error(f"Error getting reference statistics: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_aggregate_note_statistics(  # noqa: C901
    reference_id: int,
    db_path: str = DB_PATH,
) -> list[dict[str, Any]]:
    """
    Get aggregate statistics for all notes in a reference across all performances.

    This computes average values for each reference note index, normalized per performance.

    Args:
        reference_id: The reference MIDI ID
        db_path: Path to database file

    Returns:
        List of dictionaries with aggregate statistics for each note index.
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Fetch all matched notes for this reference, grouped by span
        cursor.execute(
            f"""
            SELECT
                pn.span_id,
                pn.ref_note_index,
                pn.signed_timing_error,
                pn.duration_error,
                pn.dynamic_jerkiness,
                pn.tempo_evenness,
                pn.velocity,
                pn.pitch_mismatch_error,
                pn.cluster_id,
                pn.start_time,
                pn.timing_error_category,
                pn.duration_error_category,
                pn.dynamic_jerkiness_category,
                pn.tempo_evenness_category
            FROM {NOTES_TABLE} pn
            JOIN {SPANS_TABLE} ps ON pn.span_id = ps.id
            WHERE ps.reference_id = ? AND pn.ref_note_index >= 0 AND pn.match_type = 'matched'
            """,
            (reference_id,),
        )
        rows = cursor.fetchall()

        if not rows:
            return []

        # Group by span to normalize per performance
        spans_data: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            (
                span_id,
                ref_idx,
                timing,
                duration,
                jerkiness,
                evenness,
                velocity,
                pitch_mismatch,
                cluster_id,
                start_time,
                timing_category,
                duration_category,
                jerkiness_category,
                evenness_category,
            ) = row
            if span_id not in spans_data:
                spans_data[span_id] = []
            spans_data[span_id].append(
                {
                    "ref_idx": ref_idx,
                    "timing": timing,
                    "duration": duration,
                    "jerkiness": jerkiness,
                    "evenness": evenness,
                    "velocity": velocity,
                    "pitch": pitch_mismatch,
                    "cluster_id": cluster_id,
                    "start_time": start_time,
                    "timing_category": timing_category,
                    "duration_category": duration_category,
                    "jerkiness_category": jerkiness_category,
                    "evenness_category": evenness_category,
                }
            )

        # Compute cluster offsets per span (difference from centroid)
        for notes in spans_data.values():
            cluster_groups: dict[int, list[dict[str, Any]]] = {}
            for n in notes:
                cid = n.get("cluster_id")
                if cid is None or cid < 0:
                    continue
                cluster_groups.setdefault(cid, []).append(n)

            for group in cluster_groups.values():
                if not group:
                    continue
                centroid = sum((g.get("start_time") or 0.0) for g in group) / len(group)
                for g in group:
                    g["cluster_offset"] = (g.get("start_time") or 0.0) - centroid

        # Only velocity uses min-max scaling to (-1, 1)
        # Other metrics use category-based aggregation or raw averages
        scaled_metrics = ["velocity"]
        # Raw value metrics
        raw_metrics = [
            "timing",
            "duration",
            "jerkiness",
            "evenness",
            "pitch",
            "cluster_offset",
        ]
        # Category metrics (for majority voting)
        category_metrics = {
            "timing": "timing_category",
            "duration": "duration_category",
            "jerkiness": "jerkiness_category",
            "evenness": "evenness_category",
        }

        note_aggregates: dict[int, dict[str, Any]] = {}
        note_counts: defaultdict[int, int] = defaultdict(int)

        for notes in spans_data.values():
            for n in notes:
                note_counts[n["ref_idx"]] += 1

            # Process scaled metrics with min-max normalization to (-1, 1)
            for metric in scaled_metrics:
                vals = [n.get(metric) for n in notes if n.get(metric) is not None]
                if not vals:
                    continue
                min_v = min(vals)
                max_v = max(vals)
                range_v = max_v - min_v

                for n in notes:
                    val = n.get(metric)
                    if val is None:
                        continue
                    # Normalize to (-1, 1) range
                    if range_v > 0:
                        norm_val = 2 * ((val - min_v) / range_v) - 1
                    else:
                        norm_val = 0.0

                    ref_idx = n["ref_idx"]
                    if ref_idx not in note_aggregates:
                        note_aggregates[ref_idx] = {
                            "velocity": {"sum": 0.0, "count": 0},
                            "timing": {"sum": 0.0, "count": 0},
                            "duration": {"sum": 0.0, "count": 0},
                            "jerkiness": {"sum": 0.0, "count": 0},
                            "evenness": {"sum": 0.0, "count": 0},
                            "pitch": {"sum": 0.0, "count": 0},
                            "cluster_offset": {"sum": 0.0, "count": 0},
                            "timing_categories": [],
                            "duration_categories": [],
                            "jerkiness_categories": [],
                            "evenness_categories": [],
                        }

                    note_aggregates[ref_idx][metric]["sum"] += norm_val
                    note_aggregates[ref_idx][metric]["count"] += 1

            # Process raw metrics without normalization
            for metric in raw_metrics:
                if metric == "cluster_offset":
                    continue  # Handled separately below

                vals = [n.get(metric) for n in notes if n.get(metric) is not None]
                if not vals:
                    continue

                for n in notes:
                    val = n.get(metric)
                    if val is None:
                        continue

                    ref_idx = n["ref_idx"]
                    if ref_idx not in note_aggregates:
                        note_aggregates[ref_idx] = {
                            "velocity": {"sum": 0.0, "count": 0},
                            "timing": {"sum": 0.0, "count": 0},
                            "duration": {"sum": 0.0, "count": 0},
                            "jerkiness": {"sum": 0.0, "count": 0},
                            "evenness": {"sum": 0.0, "count": 0},
                            "pitch": {"sum": 0.0, "count": 0},
                            "cluster_offset": {"sum": 0.0, "count": 0},
                            "timing_categories": [],
                            "duration_categories": [],
                            "jerkiness_categories": [],
                            "evenness_categories": [],
                        }

                    note_aggregates[ref_idx][metric]["sum"] += val
                    note_aggregates[ref_idx][metric]["count"] += 1

                    # Collect categories for majority voting
                    if metric in category_metrics:
                        cat_key = category_metrics[metric]
                        category = n.get(cat_key, "0")
                        note_aggregates[ref_idx][f"{metric}_categories"].append(
                            category
                        )

                    # Collect categories for majority voting
                    if metric in category_metrics:
                        cat_key = category_metrics[metric]
                        category = n.get(cat_key, "0")
                        note_aggregates[ref_idx][f"{metric}_categories"].append(
                            category
                        )

            # Process cluster offsets (similar to scaled but computed per span)
            for n in notes:
                cluster_offset_val = n.get("cluster_offset")
                if cluster_offset_val is None:
                    continue

                ref_idx = n["ref_idx"]
                if ref_idx not in note_aggregates:
                    note_aggregates[ref_idx] = {
                        "velocity": {"sum": 0.0, "count": 0},
                        "timing": {"sum": 0.0, "count": 0},
                        "duration": {"sum": 0.0, "count": 0},
                        "jerkiness": {"sum": 0.0, "count": 0},
                        "evenness": {"sum": 0.0, "count": 0},
                        "pitch": {"sum": 0.0, "count": 0},
                        "cluster_offset": {"sum": 0.0, "count": 0},
                        "timing_categories": [],
                        "duration_categories": [],
                        "jerkiness_categories": [],
                        "evenness_categories": [],
                    }

                note_aggregates[ref_idx]["cluster_offset"]["sum"] += cluster_offset_val
                note_aggregates[ref_idx]["cluster_offset"]["count"] += 1

        # Final result list with majority vote for categories
        result: list[dict[str, Any]] = []
        for ref_idx, stats in note_aggregates.items():
            aggregated: dict[str, Any] = {
                "ref_note_index": ref_idx,
                "times_played": note_counts.get(ref_idx, 0),
            }

            # Add averaged metrics
            for metric in [
                "velocity",
                "timing",
                "duration",
                "jerkiness",
                "evenness",
                "pitch",
                "cluster_offset",
            ]:
                if stats[metric]["count"] > 0:
                    aggregated[f"avg_{metric}"] = (
                        stats[metric]["sum"] / stats[metric]["count"]
                    )

            # Add majority vote categories
            for cat_metric in ["timing", "duration", "jerkiness", "evenness"]:
                categories = stats.get(f"{cat_metric}_categories", [])
                if categories:
                    # Find most common category (majority vote)
                    from collections import Counter

                    category_counts = Counter(categories)
                    most_common_category = category_counts.most_common(1)[0][0]
                    aggregated[f"dominant_{cat_metric}_category"] = most_common_category

            result.append(aggregated)

        result.sort(key=lambda x: x.get("ref_note_index", 0))
        return result

    except sqlite3.Error as e:
        logger.error(f"Error getting aggregate note statistics: {e}")
        return []
    finally:
        if conn:
            conn.close()

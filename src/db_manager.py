import sqlite3
from typing import List, Dict, Optional, Tuple

DB_PATH = './data/reference_library.db'
TEST_DB_PATH = './data/reference_library_test.db'
REF_TABLE = 'reference_midis'

def init_db(db_path: str = DB_PATH):
    """Initializes the SQLite database and creates the reference_midis table."""
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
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
        conn.commit()
        print(f"Database initialized at {db_path}.")
    except sqlite3.Error as e:
        print(f"Error initializing database: {e}")
    finally:
        if conn:
            conn.close()

def add_reference_midi(
    title: str, 
    composer: str, 
    performer: str, 
    filepath: str, 
    note_count: int, 
    feature_vector: str, 
    db_path: str = DB_PATH
) -> Optional[int]:
    """
    Adds a new reference MIDI's metadata and features. 
    If the file already exists, it retrieves and returns the existing ID.
    """
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        # --- 1. Check for Existing Entry ---
        cursor.execute(f"SELECT id FROM {REF_TABLE} WHERE filename = ?", (filepath,))
        existing_id = cursor.fetchone()
        
        if existing_id:
            existing_id = existing_id[0]
            print(f"File '{filepath}' already exists in DB. Reusing ID: {existing_id}.")
            return existing_id

        # --- 2. Insert New Entry ---
        cursor.execute(f"""
            INSERT INTO {REF_TABLE} (title, composer, performer, filename, note_count, feature_vector)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (title, composer, performer, filepath, note_count, feature_vector))
        
        conn.commit()
        new_id = cursor.lastrowid
        print(f"Added new reference '{title}'. New ID: {new_id}")
        return new_id
        
    except sqlite3.Error as e:
        print(f"Error processing reference: {e}")
        return None
    finally:
        if conn:
            conn.close()

def get_all_references(db_path: str = DB_PATH) -> List[Dict]:
    """Retrieves all references from the database."""
    conn = None
    references = []
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        cursor.execute(f"SELECT id, title, composer, performer, filename, note_count, feature_vector FROM {REF_TABLE}")
        rows = cursor.fetchall()
        
        cols = [column[0] for column in cursor.description]
        
        for row in rows:
            ref_data = dict(zip(cols, row))
            # Convert feature vector from string back to list of integers
            if ref_data['feature_vector']:
                # The assumption here is that the string is comma-separated integers
                ref_data['feature_vector'] = [int(p) for p in ref_data['feature_vector'].split(',')]
            references.append(ref_data)
            
        return references
    except sqlite3.Error as e:
        print(f"Error retrieving references: {e}")
        return []
    finally:
        if conn:
            conn.close()
import os
from src.common import get_logger
from .db_manager import init_db, add_reference_midi, TEST_DB_PATH
from typing import List


# def scan_directory_for_references(ref_dir: str) -> List[str]:
#     """
#     Scans a directory for MIDI files and returns a list of file paths.
#     """
#     files = []
#     for file in os.listdir(ref_dir):
#         if file.endswith('.mid'):
#             files.append(os.path.join(ref_dir, file))
#     return files

def get_session_by_id(session_library, session_id: int):
    # TODO: Stub method for now, 
    return None
    for session in session_library:
        if session['id'] == session_id:
            return session
    

# def prepare_reference_library(ref_dir: str, db_path: str = TEST_DB_PATH) -> None:
#     """Adds all references from a directory (or dummy data) to the DB."""
    
    
#     if os.path.exists(db_path) and db_path == TEST_DB_PATH:
#         os.remove(db_path)
#     init_db(db_path)
#     print("--- ⚙️ Database Initialized ---")

#     # 2. Get References (Real or Dummy)
    
#     refs_to_add = scan_directory_for_references(ref_dir)

        
#     if not refs_to_add:
#         print("🚨 No references loaded. Scan will be empty.")
#         return

#     # 3. Add to DB
#     print(f"Found {len(refs_to_add)} references to add.")
    
#     for filename in refs_to_add:
#         add_reference_midi(
#             filepath=filename,
#             title=os.path.basename(filename),
#             composer="Computer",
#             db_path=TEST_DB_PATH
#         )

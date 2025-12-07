import os
import sys
import argparse
from typing import List, Dict, Tuple
import numpy as np
from datetime import datetime
import time
from src.common import get_logger
logger = get_logger(__name__)
# NOTE: Assuming TEST_DB_PATH is now defined in src/db_manager.py
from src.db_manager import init_db, add_reference_midi, get_all_references, add_practice_session, TEST_DB_PATH
from src.session_analysis import scan_performance
from src.note import Note 
from src.load_midi import load_midi_notes, 
from src.library_manager imort scan_directory_for_references, prepare_reference_library
# --- Constants for Fallback ---
DUMMY_REF_FILENAME = "./data/ref_c_scale_dummy.mid"
DUMMY_PERF_FILENAME = "./data/perf_session_dummy.mid"

# --- Placeholder/Mocking Functions ---



def scan_directory_for_references(ref_dir: str) -> List[str]:
    """
    Scans a directory for MIDI files and returns a list of file paths.
    """
# In a real test, you'd add logic to look for *.mid files here
    if ref_dir == 'dummy':
        return [DUMMY_REF_FILENAME]
    files = []
    for file in os.listdir(ref_dir):
        if file.endswith('.mid'):
            files.append(os.path.join(ref_dir, file))
    return files


def create_mock_notes(pitches: List[int], start_time_offset: float = 0.0) -> List[Note]:
    """Creates a list of mock Note objects for testing."""
    notes = []
    current_time = start_time_offset
    duration = 0.5
    
    for pitch in pitches:
        notes.append(
            Note(
                pitch=pitch,
                start_time=current_time,
                end_time=current_time + duration,
                velocity=100
            )
        )
        current_time += duration
        
    return notes


def create_pitch_vector_mock(midi_notes: List[Note]) -> str:
    """Mock implementation of the feature extraction from load_midi.py"""
    if not midi_notes:
        return ""
    pitches = [str(note.pitch) for note in midi_notes]
    return ",".join(pitches)

# --- Core Logic ---

def prepare_reference_library(ref_dir: str, db_path = TEST_DB_PATH) -> None:
    """Adds all references from a directory (or dummy data) to the DB."""
    
    
    if os.path.exists(db_path) and db_path == TEST_DB_PATH:
        os.remove(db_path)
    init_db(db_path)
    print("--- ⚙️ Database Initialized ---")

    # 2. Get References (Real or Dummy)
    if ref_dir:
        refs_to_add = scan_directory_for_references(ref_dir)
    else:
        # Fallback to dummy data if no directory provided
        refs_to_add = scan_directory_for_references('dummy')
        
    if not refs_to_add:
        print("🚨 No references loaded. Scan will be empty.")
        return

    # 3. Add to DB
    print(f"Found {len(refs_to_add)} references to add.")
    
    for filename in refs_to_add:
        add_reference_midi(
            filepath=filename,
            title=os.path.basename(filename),
            composer="Computer",
            db_path=TEST_DB_PATH
        )

# --- Main Execution ---

def run_full_scan_test(performance_path: str, reference_dir: str, db_path: str = TEST_DB_PATH):
    """Initializes DB, adds references, loads performance, and runs the scanning pipeline."""
    
    print("--- 🎶 MIDI Performance Analyzer Test Pipeline ---")
    
    # 1. Setup Data Directory
    if not os.path.exists('./data'):
        os.makedirs('./data')

    # 2. Prepare Reference Library (Populates the DB)
    prepare_reference_library(reference_dir)

    # 3. Load References from DB
    reference_library = get_all_references(db_path)
    if not reference_library:
        print("\n🚫 Aborting scan: Reference library is empty.")
        return

    # 4. Load Performance Data (Real or Dummy)
    print("\nLoading Performance Data...")
    
    perf_path = performance_path if performance_path else DUMMY_PERF_FILENAME
    performance_notes = load_midi_notes(perf_path)
    
    if not performance_notes:
        print(f"🚫 Could not load performance notes from: {perf_path}. Aborting.")
        return

    print(f"Performance File: **{perf_path}**")
    print(f"Performance Length: {len(performance_notes)} notes.")

    # 5. Run Session Scan
    print("\n--- 🔎 Running Session Analysis Scan ---")

    matched_spans_by_ref = scan_performance(performance_notes, reference_library)

    # 6. Report Results and Save Session Data (Mock Save)
    print("\n--- 📋 Scan Results ---")
    
    if matched_spans_by_ref:
        print(f"Found matches for {len(matched_spans_by_ref)} references.")
        
        # MOCK SESSION SAVE
        # Prepare mock spans data for the DB save
        mock_spans_data = []
        for ref_id, spans in matched_spans_by_ref.items():
            ref_title = next(r['title'] for r in reference_library if r['id'] == ref_id)
            for start_idx, end_idx in spans:
                mock_spans_data.append({
                    "ref_id": ref_id,
                    "ref_title": ref_title,
                    "start_note_index": start_idx,
                    "end_note_index": end_idx,
                    "analysis_results": {"dtw_cost": 0.0, "avg_tempo_ratio": 1.0}
                })
        
        # MOCK ADD SESSION TO DB
        add_practice_session(
            timestamp=datetime.now().isoformat(),
            filename=perf_path,
            duration=performance_notes[-1].end_time if performance_notes else 0.0,
            spans_analysis=mock_spans_data
        )

    else:
        print("No matches found for any reference.")
        
    # Final Output Reporting (Similar to original)
    for ref_id, spans in matched_spans_by_ref.items():
        ref_title = next(r['title'] for r in reference_library if r['id'] == ref_id)
        print(f"\nReference ID {ref_id} ({ref_title}): Found {len(spans)} span(s)")
        
        for i, (start_idx, end_idx) in enumerate(spans):
            start_note = performance_notes[start_idx]
            end_note = performance_notes[end_idx]
            
            print(f"  Span {i+1}:")
            print(f"    Start Index: **{start_idx}** (Time: {start_note.start_time:.2f}s, Pitch: {start_note.pitch})")
            print(f"    End Index: **{end_idx}** (Time: {end_note.end_time:.2f}s, Pitch: {end_note.pitch})")


if __name__ == "__main__":
    # Setup Argument Parser
    parser = argparse.ArgumentParser(
        description="Run the PPA scan pipeline with real or dummy data.",
        epilog="Example: python test_pipeline.py --performance my_session.mid --ref_dir /path/to/scores"
    )
    
    parser.add_argument(
        "-p", "--performance", 
        type=str, 
        default="", 
        help="Path to the performance MIDI file to scan. (Defaults to dummy data if not provided)."
    )
    parser.add_argument(
        "-r", "--ref_dir", 
        type=str, 
        default="", 
        help="Directory containing reference MIDI files. (Defaults to dummy data if not provided)."
    )
    
    args = parser.parse_args()
    
    # Run the test
    run_full_scan_test(args.performance, args.ref_dir)
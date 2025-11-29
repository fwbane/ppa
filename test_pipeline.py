import os
import sys
from typing import List, Dict, Tuple
import numpy as np

# Adjust the Python path to import modules from the src directory
#sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), 'src')))

# Import modules from src
from src.db_manager import init_db, add_reference_midi, get_all_references, TEST_DB_PATH
from src.session_analysis import scan_performance
from src.note import Note # Need the Note object for performance data

# --- Mocking Data Functions ---

def create_mock_notes(pitches: List[int], start_time_offset: float = 0.0) -> List[Note]:
    """Creates a list of mock Note objects for testing."""
    notes = []
    current_time = start_time_offset
    duration = 0.5  # Fixed duration for simplicity
    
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

# --- Main Test Execution ---

def run_full_scan_test():
    """Initializes DB, adds a reference, and tests the scanning pipeline."""
    
    # 1. Setup and Initialization
    if not os.path.exists('./data'):
        os.makedirs('./data')
    
    # Ensure a fresh database for testing
    if os.path.exists(TEST_DB_PATH):
        os.remove(TEST_DB_PATH)
        
    init_db()
    print("--- ⚙️ Database and Environment Setup Complete ---")

    # 2. Define Mock Reference Data (A simple C major scale)
    REF_PITCHES = [60, 62, 64, 65, 67, 69, 71, 72]
    ref_notes = create_mock_notes(REF_PITCHES)
    
    ref_title = "C Major Scale Ascending"
    ref_filename = "./data/ref_c_scale.mid"
    ref_vector = create_pitch_vector_mock(ref_notes)
    
    # 3. Add Reference to Library
    ref_id = add_reference_midi(
        title=ref_title,
        composer="Anonymous",
        performer="Software",
        filepath=ref_filename,
        note_count=len(ref_notes),
        feature_vector=ref_vector
    )
    
    if ref_id is None:
        print("\n🚨 Failed to add reference. Test aborted.")
        return

    print(f"\n✅ Reference added successfully. ID: {ref_id}")
    
    # 4. Define Mock Performance Data (The session recording)
    # Scenario: Junk notes (0s), two clean repetitions of the scale (4s, 10s), then junk.
    PERF_PITCHES = (
        [50, 51, 52] +                  # Junk Start
        REF_PITCHES +                   # Match 1 (Perfect)
        [80, 80] +                      # Filler notes/short gap
        REF_PITCHES +                   # Match 2 (Perfect)
        [70, 70, 70, 70, 70, 70] +      # Long gap/break (gap threshold test)
        [60, 62, 64] +                  # Match 3 (Partial match/restarts)
        [90, 91]                        # Junk End
    )
    
    performance_notes = create_mock_notes(PERF_PITCHES, start_time_offset=1.0)
    print(f"Performance Length: {len(performance_notes)} notes.")

    # 5. Load References from DB
    reference_library = get_all_references()
    
    # 6. Run Session Scan
    print("\n--- 🔎 Running Session Analysis Scan ---")


    # Pass the performance notes and the loaded library to the scanner
    matched_spans_by_ref = scan_performance(performance_notes, reference_library)

    # 7. Report Results
    print("\n--- 📋 Scan Results ---")
    if not matched_spans_by_ref:
        print("No matches found for any reference.")
        return

    for ref_id, spans in matched_spans_by_ref.items():
        ref_title = next(r['title'] for r in reference_library if r['id'] == ref_id)
        
        print(f"\nReference ID {ref_id} ({ref_title}): Found {len(spans)} span(s)")
        
        for i, (start_idx, end_idx) in enumerate(spans):
            start_note = performance_notes[start_idx]
            end_note = performance_notes[end_idx]
            
            # Print the start/end indices and the actual time values
            print(f"  Span {i+1}:")
            print(f"    Start Index: **{start_idx}** (Time: {start_note.start_time:.2f}s, Pitch: {start_note.pitch})")
            print(f"    End Index: **{end_idx}** (Time: {end_note.end_time:.2f}s, Pitch: {end_note.pitch})")
            
            # Check the expected number of matches: 2 perfect, 1 partial/failed merge
            if len(spans) == 2 and i == 1:
                 print("    (Expected: Two separate spans due to the large gap, this looks correct.)")


if __name__ == "__main__":
    # Ensure the data directory exists
    if not os.path.exists('./data'):
        os.makedirs('./data')
        
    # Run the test
    run_full_scan_test()
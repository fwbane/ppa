"""
Test script to debug Bach prelude identification.

Tests the identification pipeline with:
- Performance: './data/performance/20251203_wtc2_prelude7_fixed.mid'
- Reference: './data/reference/bach_wtc2_Prelude7.mid'
"""

import os
from pathlib import Path

from src.common import get_logger
from src.load_midi import load_midi_notes, create_pitch_vector
from src.session_analysis import scan_performance
from src.db_manager import init_db, add_reference_midi, TEST_DB_PATH

logger = get_logger(__name__)

# File paths
PERFORMANCE_PATH = './data/performance/20251203_wtc2_prelude7_fixed.mid'
REFERENCE_PATH = './data/reference/bach_wtc2_Prelude7.mid'


def test_bach_identification():
    """Run identification pipeline for Bach prelude."""
    print("="*60)
    print("Bach Prelude Identification Test")
    print("="*60)
    
    # 1. Validate files exist
    print("\n[Step 1] Validating files...")
    if not os.path.exists(PERFORMANCE_PATH):
        print(f"❌ Performance file not found: {PERFORMANCE_PATH}")
        return
    if not os.path.exists(REFERENCE_PATH):
        print(f"❌ Reference file not found: {REFERENCE_PATH}")
        return
    print(f"✅ Performance file: {PERFORMANCE_PATH}")
    print(f"✅ Reference file: {REFERENCE_PATH}")
    
    # 2. Load notes
    print("\n[Step 2] Loading MIDI files...")
    try:
        performance_notes = load_midi_notes(PERFORMANCE_PATH)
        reference_notes = load_midi_notes(REFERENCE_PATH)
        print(f"✅ Performance notes: {len(performance_notes)}")
        print(f"✅ Reference notes: {len(reference_notes)}")
        
        # Show first few notes
        print(f"\nPerformance first 10 notes (pitch): {[n.pitch for n in performance_notes[:10]]}")
        print(f"Reference first 10 notes (pitch): {[n.pitch for n in reference_notes[:10]]}")
    except Exception as e:
        print(f"❌ Error loading MIDI files: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 3. Initialize database and add reference
    print("\n[Step 3] Setting up reference in database...")
    try:
        # Clean test DB
        if os.path.exists(TEST_DB_PATH):
            os.remove(TEST_DB_PATH)
        init_db(TEST_DB_PATH)
        
        # Add reference
        ref_id = add_reference_midi(
            filepath=REFERENCE_PATH,
            title="Bach WTC2 Prelude 7",
            composer="J.S. Bach",
            db_path=TEST_DB_PATH
        )
        print(f"✅ Reference added with ID: {ref_id}")
    except Exception as e:
        print(f"❌ Error setting up database: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 4. Get reference library
    print("\n[Step 4] Loading reference library...")
    try:
        from src.db_manager import get_all_references
        reference_library = get_all_references(TEST_DB_PATH)
        print(f"✅ Loaded {len(reference_library)} reference(s)")
        
        # Show reference details
        for ref in reference_library:
            print(f"  - ID: {ref['id']}, Title: {ref['title']}, Notes: {ref['note_count']}")
            feature_vec = ref.get('feature_vector', '')
            if isinstance(feature_vec, str):
                vec_list = [int(p) for p in feature_vec.split(',')]
            else:
                vec_list = feature_vec
            print(f"    First 20 pitches: {vec_list[:20]}")
    except Exception as e:
        print(f"❌ Error loading reference library: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 5. Create performance pitch vector
    print("\n[Step 5] Creating performance pitch vector...")
    perf_pitches = [n.pitch for n in performance_notes]
    print(f"✅ Performance pitch vector length: {len(perf_pitches)}")
    print(f"   First 50 pitches: {perf_pitches[:50]}")
    print(f"   Pitch range: {min(perf_pitches)} - {max(perf_pitches)}")
    
    # 6. Run scan with debug output
    print("\n[Step 6] Running identification scan (with debug output)...")
    print("-" * 60)
    try:
        # Enable debug mode by setting logger level
        import logging
        logging.basicConfig(level=logging.DEBUG)
        
        detected_spans = scan_performance(
            performance_notes=performance_notes,
            reference_library=reference_library,
            use_dtw_refinement=True,
            use_progressive_expansion=True
        )
        
        print("-" * 60)
        print(f"\n✅ Scan completed")
        print(f"   Detected spans: {len(detected_spans)} reference(s) matched")
        
        for ref_id, spans in detected_spans.items():
            ref_info = next((r for r in reference_library if r['id'] == ref_id), None)
            ref_title = ref_info['title'] if ref_info else f"Ref {ref_id}"
            print(f"   - {ref_title} (ID: {ref_id}): {len(spans)} span(s)")
            for i, (start, end) in enumerate(spans):
                print(f"     Span {i+1}: notes {start} to {end} (length: {end - start + 1})")
        
        if not detected_spans:
            print("\n❌ No matches found!")
            print("\nDebugging information:")
            print(f"   Reference length: {len(reference_notes)} notes")
            print(f"   Performance length: {len(performance_notes)} notes")
            
            # Check if reference start note appears in performance
            ref_start_pitch = reference_notes[0].pitch if reference_notes else None
            if ref_start_pitch:
                perf_start_matches = [i for i, n in enumerate(performance_notes) if n.pitch == ref_start_pitch]
                print(f"   Reference start pitch ({ref_start_pitch}) appears in performance at indices: {perf_start_matches[:10]}...")
                
    except Exception as e:
        print(f"❌ Error during scan: {e}")
        import traceback
        traceback.print_exc()
        return
    
    print("\n" + "="*60)
    print("Test completed!")
    print("="*60)


if __name__ == "__main__":
    test_bach_identification()


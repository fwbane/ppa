"""
Full pipeline test: from file path to saved database entry.

Tests the complete workflow:
1. Initialize database
2. Load/add references
3. Create Session
4. Scan and identify spans
5. Create Performance objects
6. Run DTW analysis
7. Process results
8. Save to database
9. Verify results
"""

import os
import argparse
import shutil
from pathlib import Path
from typing import List

from src.common import get_logger
from src.db_manager import init_db, add_reference_midi, get_all_references, get_session_by_id, TEST_DB_PATH
from src.session import Session

logger = get_logger(__name__)

# Constants for fallback
DUMMY_REF_FILENAME = "./data/ref_c_scale_dummy.mid"
DUMMY_PERF_FILENAME = "./data/perf_session_dummy.mid"


def scan_directory_for_references(ref_dir: str) -> List[str]:
    """
    Scans a directory for MIDI files and returns a list of file paths.
    """
    if ref_dir == 'dummy':
        return [DUMMY_REF_FILENAME] if os.path.exists(DUMMY_REF_FILENAME) else []
    
    files = []
    if os.path.exists(ref_dir):
        for file in os.listdir(ref_dir):
            if file.endswith('.mid') or file.endswith('.midi'):
                files.append(os.path.join(ref_dir, file))
    return files


def prepare_reference_library(ref_dir: str, db_path: str = TEST_DB_PATH) -> None:
    """Adds all references from a directory (or dummy data) to the DB."""
    # if os.path.exists(db_path) and db_path == TEST_DB_PATH:
    #     os.remove(db_path)
    init_db(db_path)
    print("--- ⚙️ Database Initialized ---")

    # Get References (Real or Dummy)
    if ref_dir:
        refs_to_add = scan_directory_for_references(ref_dir)
    else:
        refs_to_add = scan_directory_for_references('dummy')
        
    if not refs_to_add:
        print("🚨 No references loaded. Scan will be empty.")
        return

    # Add to DB
    print(f"Found {len(refs_to_add)} references to add.")
    
    for filename in refs_to_add:
        if os.path.exists(filename):
            add_reference_midi(
                filepath=filename,
                title=os.path.basename(filename),
                composer="Computer",
                db_path=TEST_DB_PATH
            )
        else:
            print(f"⚠️  Reference file not found: {filename}")


def test_full_pipeline(performance_path: str, reference_dir: str, db_path: str = TEST_DB_PATH):
    """
    Tests the complete pipeline from file path to saved database entry.
    
    Args:
        performance_path: Path to performance MIDI file
        reference_dir: Directory containing reference MIDI files
        db_path: Path to database file
    """
    print("\n" + "="*60)
    print("--- 🎶 Full Pipeline Test ---")
    print("="*60)
    
    # 1. Setup Data Directory
    if not os.path.exists('./data'):
        os.makedirs('./data')
    
    # 2. Prepare Reference Library (Populates the DB)
    print("\n[Step 1/9] Preparing reference library...")
    prepare_reference_library(reference_dir, db_path)
    
    # 3. Load References from DB
    print("\n[Step 2/9] Loading references from database...")
    reference_library = get_all_references(db_path)
    if not reference_library:
        print("\n🚫 Aborting test: Reference library is empty.")
        return
    
    print(f"Loaded {len(reference_library)} references from database")
    
    # 4. Validate Performance File
    print("\n[Step 3/9] Validating performance file...")
    perf_path = performance_path if performance_path and os.path.exists(performance_path) else None
    
    if not perf_path:
        print(f"🚫 Performance file not found: {performance_path}")
        print("Please provide a valid performance MIDI file path.")
        return
    
    print(f"Performance File: {perf_path}")
    
    # 5. Create Session Object
    print("\n[Step 4/10] Creating Session object...")
    try:
        session = Session(performance_file_path=perf_path)
        print(f"Loaded {len(session.performance_notes)} performance notes")
        print(f"Session duration: {session.duration:.2f} seconds")
    except Exception as e:
        print(f"🚫 Error creating session: {e}")
        return
    
    # 6. Scan and Identify Spans
    print("\n[Step 5/10] Scanning performance and identifying spans...")
    try:
        session.scan_and_identify(reference_library)
        total_spans = sum(len(spans) for spans in session.detected_spans.values())
        print(f"Found {total_spans} total spans across {len(session.detected_spans)} references")
        
        for ref_id, spans in session.detected_spans.items():
            ref_title = next((r['title'] for r in reference_library if r['id'] == ref_id), f"Ref {ref_id}")
            print(f"  - {ref_title}: {len(spans)} span(s)")
    except Exception as e:
        print(f"🚫 Error during scanning: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 7. Create Performance Objects
    print("\n[Step 6/10] Creating Performance objects for each span...")
    try:
        session.create_performances(reference_library)
        total_performances = sum(len(perfs) for perfs in session.performances.values())
        print(f"Created {total_performances} Performance objects")
    except Exception as e:
        print(f"🚫 Error creating performances: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 8. Run DTW Analysis
    print("\n[Step 7/10] Running DTW analysis on all performances...")
    try:
        session.run_dtw_analysis(sakoe_chiba_band=0.15)
        print("DTW analysis completed")
    except Exception as e:
        print(f"🚫 Error during DTW analysis: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 9. Process Results
    print("\n[Step 8/10] Processing DTW results...")
    try:
        session.process_all_results()
        print("Results processing completed")
    except Exception as e:
        print(f"🚫 Error processing results: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 10. Save Visualizations
    print("\n[Step 9/10] Saving visualizations...")
    try:
        # Get basename of performance file (without extension)
        perf_basename = Path(perf_path).stem
        
        # Create visualization directory
        viz_dir = Path("visualizations") / perf_basename
        
        # If directory exists, delete all contents before creating new visualizations
        if viz_dir.exists():
            for item in viz_dir.iterdir():
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item)
            print(f"Cleaned existing directory: {viz_dir}")
        
        # Create directory (if it doesn't exist)
        viz_dir.mkdir(parents=True, exist_ok=True)
        
        # Create a lookup dict for reference titles
        ref_lookup = {ref['id']: ref for ref in reference_library}
        
        # Save visualization for each performance
        viz_count = 0
        for ref_id, performance_list in session.performances.items():
            ref_data = ref_lookup.get(ref_id, {})
            ref_title = ref_data.get('title', f"Reference_{ref_id}")
            
            # Sanitize filename (remove invalid characters)
            safe_title = "".join(c for c in ref_title if c.isalnum() or c in (' ', '-', '_')).strip()
            safe_title = safe_title.replace(' ', '_')
            
            for i, performance in enumerate(performance_list):
                # Create filename: title_span_index.png
                if len(performance_list) > 1:
                    filename = f"{safe_title}_{i+1}.png"
                else:
                    filename = f"{safe_title}.png"
                
                png_path = viz_dir / filename
                
                try:
                    performance.visualize(save_path=str(png_path))
                    viz_count += 1
                    print(f"  ✅ Saved: {filename}")
                except Exception as viz_error:
                    print(f"  ⚠️  Failed to save {filename}: {viz_error}")
        
        print(f"✅ Saved {viz_count} visualization(s) to {viz_dir}")
    except Exception as e:
        print(f"🚫 Error saving visualizations: {e}")
        import traceback
        traceback.print_exc()
        # Don't return - continue with database save
    
    # 11. Save to Database
    print("\n[Step 10/10] Saving session to database...")
    try:
        session_id = session.save_to_db(db_path=db_path)
        if session_id:
            print(f"✅ Session saved with ID: {session_id}")
        else:
            print("🚫 Failed to save session to database")
            return
    except Exception as e:
        print(f"🚫 Error saving to database: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 12. Verify Database Entry
    print("\n[Verification] Verifying database entry...")
    try:
        saved_session = get_session_by_id(session_id, db_path)
        if saved_session:
            print(f"✅ Verified: Session {session_id} found in database")
            print(f"   - Timestamp: {saved_session.get('timestamp')}")
            print(f"   - Filename: {saved_session.get('filename')}")
            print(f"   - Duration: {saved_session.get('duration'):.2f}s")
            print(f"   - Spans: {len(saved_session.get('spans', []))}")
        else:
            print(f"🚫 Verification failed: Session {session_id} not found in database")
    except Exception as e:
        print(f"🚫 Error verifying database entry: {e}")
    
    # 13. Print Summary
    print("\n" + "="*60)
    print("--- 📊 Pipeline Test Summary ---")
    print("="*60)
    print(f"Performance File: {perf_path}")
    print(f"Performance Notes: {len(session.performance_notes)}")
    print(f"References Scanned: {len(reference_library)}")
    print(f"References Matched: {len(session.detected_spans)}")
    print(f"Total Spans Detected: {sum(len(spans) for spans in session.detected_spans.values())}")
    print(f"Total Performances Created: {sum(len(perfs) for perfs in session.performances.values())}")
    print(f"Session ID: {session_id}")
    print(f"Session Duration: {session.duration:.2f} seconds")
    print("="*60)
    print("✅ Full pipeline test completed successfully!")
    print("="*60 + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Test the full pipeline from file path to saved database entry.",
        epilog="Example: python test_full_pipeline.py --performance data/performance/20241004_scales.mid --ref_dir data/reference"
    )
    
    parser.add_argument(
        "-p", "--performance",
        type=str,
        default="",
        help="Path to the performance MIDI file to analyze."
    )
    
    parser.add_argument(
        "-r", "--ref_dir",
        type=str,
        default="",
        help="Directory containing reference MIDI files. (Defaults to data/reference if not provided)."
    )
    
    args = parser.parse_args()
    
    # Default to data/reference if not provided
    ref_dir = args.ref_dir if args.ref_dir else "./data/reference"
    
    # Run the test
    test_full_pipeline(args.performance, ref_dir)


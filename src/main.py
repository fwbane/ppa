"""Module docstring."""

import argparse
import sys
from typing import Dict

import numpy as np

from .common import get_logger
from .performance import Performance

logger = get_logger(__name__)


# # --- Configuration ---
# # Example Weights - these control the DTW and error sensitivity
# ANALYSIS_WEIGHTS: Dict[str, float] = {
#     "pitch_mismatch": 5.0,  # High cost for wrong note
#     "timing_mismatch": 1.0,  # Cost for early/late note (tempo-independent now!)
#     "duration_mismatch": 0.5,  # Cost for too short/too long note
#     "velocity_mismatch": 0.1,  # Cost for dynamics deviation
#     "gap_penalty": 20.0,  # High cost for missed/additional note
# }
# # --- End Configuration ---


# def print_summary(analysis: Performance) -> None:
#     """Prints a high-level summary of the analysis results."""

#     print("\n--- 📝 Analysis Summary ---")

#     ref_count = len(analysis.reference_notes)
#     perf_count = len(analysis.performance_notes)

#     # 1. Alignment Score
#     print(f"Total DTW Alignment Score: **{analysis.alignment_score:.2f}**")
#     print("-" * 30)

#     # 2. Count Analysis
#     print(f"Reference Notes (N): {ref_count}")
#     print(f"Performance Notes (M): {perf_count}")

#     # Count categories from the processed reference notes
#     matched_count = sum(
#         1 for n in analysis.reference_notes if n.match_type == "matched"
#     )
#     missed_count = sum(
#         1 for n in analysis.reference_notes if n.match_type == "missed"
#     )
#     additional_count = sum(
#         1 for n in analysis.performance_notes if n.match_type == "additional"
#     )

#     print(f"Notes Matched/Substituted: **{matched_count}**")
#     print(f"Reference Notes Missed: **{missed_count}**")
#     print(f"Performance Notes Added: **{additional_count}**")
#     print("-" * 30)

#     # 3. Timing and Error Examples

#     # Filter notes that were matched and have a significant timing error (e.g., top 3)
#     matched_errors = sorted(
#         [n for n in analysis.reference_notes if n.match_type == "matched"],
#         key=lambda n: abs(n.signed_timing_error),
#         reverse=True,
#     )

#     print("Top 3 Timing Errors (Local Deviation):")
#     for i, note in enumerate(matched_errors[:3]):
#         # Find the aligned performance note for pitch reference
#         perf_idx = [
#             n
#             for n in analysis.performance_notes
#             if n.ref_note_index == analysis.reference_notes.index(note)
#         ][0]

#         # Determine early/late
#         timing_str = "EARLY" if note.signed_timing_error < 0 else "LATE"

#         # Note: Pitch 60 is Middle C.
#         print(
#             f"  {i + 1}. Ref Index {analysis.reference_notes.index(note)}, Pitch {perf_idx.pitch} ({note.error_category}): "
#             f"**{abs(note.signed_timing_error):.3f}s** {timing_str} "
#             f"(Cost: {note.error_cost:.2f})"
#         )

#     print("Min, Max, Mean and STD of Errors")
#     # Get second minimum since first note is always 0 lolz
#     print(
#         f"  Min: {np.partition([n.error_cost for n in analysis.reference_notes], 1)[1]}"
#     )
#     print(f"  Max: {np.max([n.error_cost for n in analysis.reference_notes])}")
#     print(
#         f"  Mean: {np.mean([n.error_cost for n in analysis.reference_notes])}"
#     )
#     print(f"  STD: {np.std([n.error_cost for n in analysis.reference_notes])}")

#     # Show an example of a missed or added note
#     if missed_count > 0:
#         print(
#             f"\nExample Missed Note: Ref Index {analysis.reference_notes[missed_count - 1].ref_note_index} was missed."
#         )

#     if additional_count > 0:
#         added_note = [
#             n
#             for n in analysis.performance_notes
#             if n.match_type == "additional"
#         ][0]
#         print(
#             f"Example Additional Note: Start time {added_note.start_time:.3f}s, Mapped to Ref time {added_note.mapped_start_time:.3f}s."
#         )


# def main(ref_path: str, perf_path: str) -> None:
#     """Loads files, runs analysis, and prints results."""
#     print("--- 🎶 MIDI Performance Analyzer ---")
#     print(f"Reference File: {ref_path}")
#     print(f"Performance File: {perf_path}")
#     print("-" * 30)

#     try:
#         # 1. Initialization and Loading
#         analysis = Performance(ref_path, perf_path)

#         if not analysis.reference_notes or not analysis.performance_notes:
#             print("\n🚨 Error: One or both MIDI files failed to load notes.")
#             return

#         print(
#             f"Loaded {len(analysis.reference_notes)} reference notes and {len(analysis.performance_notes)} performance notes."
#         )

#         # 2. Run DTW and Post-processing
#         print("\nStarting DTW Alignment and Tempo Analysis...")
#         analysis.run_dtw_analysis(weights=ANALYSIS_WEIGHTS)
#         print("Analysis Complete.")

#         # 3. Print Results
#         print_summary(analysis)

#     except Exception as e:
#         print(f"\n🚫 An unexpected error occurred during analysis: {e}")
#         # In a real app, you'd log the full traceback here
#         sys.exit(1)


# if __name__ == "__main__":
#     # Setup Argument Parser
#     parser = argparse.ArgumentParser(
#         description="Compare a performance MIDI against a reference MIDI using DTW.",
#         epilog="Example: python main.py reference.mid performance.mid",
#     )

#     # Define required arguments
#     parser.add_argument(
#         "reference_file",
#         type=str,
#         help="Path to the reference MIDI file (score).",
#     )
#     parser.add_argument(
#         "performance_file",
#         type=str,
#         help="Path to the performance MIDI file (user input).",
#     )

#     args = parser.parse_args()

#     # Run the main function
#     main(args.reference_file, args.performance_file)

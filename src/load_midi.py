# import pretty_midi
from typing import List, Tuple

from .common import get_logger
from .common.io import load_midi
from .note import Note

logger = get_logger(__name__)
# Define the type for a single note event for clarity
NoteEvent = Tuple[int, float, float, int]


def load_midi_notes(midi_file_path: str) -> List[NoteEvent]:
    """
    Loads a MIDI file and extracts essential note event data for DTW analysis.

    The output format is a list of tuples: (pitch, start_time, end_time, velocity).

    Args:
        midi_file_path: The full path to the MIDI file.

    Returns:
        A list of NoteEvent tuples.
    """

    print(f"Loading MIDI file: {midi_file_path}")

    try:
        # Load the MIDI file using pretty_midi
        midi_data = load_midi(midi_file_path)
    except Exception as e:
        print(f"Error loading MIDI file: {e}")
        return []

    note_events: List[Note] = []

    # Iterate through all instruments found in the MIDI file
    for instrument in midi_data.instruments:
        # Skip instruments that are not pianos (optional, but good for filtering)
        # Note: pretty_midi infers instrument type, which may not be perfect.
        if instrument.is_drum:
            continue

        # Iterate over the notes of the current instrument
        for note in instrument.notes:
            # Extract the required features: pitch, start time, end time, velocity
            note_events.append(
                Note(
                    pitch=note.pitch,
                    start_time=note.start,
                    end_time=note.end,
                    velocity=note.velocity,
                )
            )

    note_events.sort(
        key=lambda x: x.start_time
    )  # Sort by start_time (index 1)

    print(f"Successfully extracted {len(note_events)} note events.")

    return note_events

def create_pitch_vector(midi_notes: List[Note]) -> str:
    """
    Creates the pitch sequence vector (V_R) for fast subsequence scanning.
    
    Returns:
        A comma-separated string of pitches (e.g., "60,62,64,65").
    """
    if not midi_notes:
        return ""
    pitches = [str(note.pitch) for note in midi_notes]
    return ",".join(pitches)
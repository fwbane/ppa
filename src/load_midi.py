# import pretty_midi
from typing import List
import os

from .common import get_logger
from .common.io import load_midi
from .note import Note
from .dtw import preprocess_sort_chords

logger = get_logger(__name__)

def load_midi_notes(midi_file_path: str) -> List[Note]:
    """
    Loads a MIDI file and extracts essential note event data for DTW analysis.

    The output format is a list of tuples: (pitch, start_time, end_time, velocity).

    Args:
        midi_file_path: The full path to the MIDI file.

    Returns:
        A list of Note objects.
    """

    logger.debug(f"Loading MIDI file: {midi_file_path}")

    try:
        # Load the MIDI file using pretty_midi
        midi_data = load_midi(midi_file_path)
    except Exception as e:
        logger.info(f"Error loading MIDI file: {e}")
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
                    duration=note.end - note.start,
                )
            )

    note_events.sort(
        key=lambda x: x.start_time
    )  # Sort by start_time (index 1)

    # Identify clusters (chords)
    tolerance = 0.05
    i = 0
    cluster_counter = 0
    while i < len(note_events):
        # Find group of notes starting within tolerance of the current note
        window_start = note_events[i].start_time
        j = i
        chord_group = []
        
        while j < len(note_events) and (note_events[j].start_time - window_start) <= tolerance:
            chord_group.append(note_events[j])
            j += 1
        
        # If there's more than one note in the group, it's a chord/cluster
        if len(chord_group) > 1:
            for n in chord_group:
                n.cluster_id = cluster_counter
            cluster_counter += 1
        else:
            # Single note: reset cluster_id
            chord_group[0].cluster_id = -1
        i = j

    # add previous_time_offset and next_time_offset
    previous_note = None
    for i, note in enumerate(note_events):
        if i == 0:
            note.previous_time_offset = 0.0
        elif i == len(note_events) - 1:
            note.previous_time_offset = note.start_time - previous_note.start_time
            note.next_time_offset = 0.0
        else:
            note.previous_time_offset = note.start_time - previous_note.start_time
            previous_note.next_time_offset = note.start_time - previous_note.start_time
        previous_note = note
    logger.debug(f"Successfully extracted {len(note_events)} note events.")
    return note_events


def create_pitch_vector(midi_notes: List[Note], num_notes: int = 100) -> str:
    """
    Creates the pitch sequence vector (V_R) for fast subsequence scanning.

    Returns:
        A list of pitches (e.g., [60,62,64,65]).
    """
    if not midi_notes:
        return ""
    if len(midi_notes) < num_notes:
        num_notes = len(midi_notes)
    notes = preprocess_sort_chords(midi_notes[:num_notes])
    pitches = [int(note.pitch) for note in notes]
    return pitches

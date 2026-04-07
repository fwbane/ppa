import numpy as np
from dtaidistance.subsequence.dtw import subsequence_alignment

from .alignmentResult import AlignmentResult
from .common import get_logger
from .note import Note

logger = get_logger(__name__)

# Chord tolerance for grouping simultaneous notes
DEFAULT_CHORD_TOLERANCE = 0.05
# DEFAULT_CHORD_TOLERANCE = 0.05   # Consider a more permissive tolerance

THRESHOLDS = {"arp": 0.15, "scale": 0.15, "default": 0.35}

REFINED_THRESHOLDS = {"arp": 6.0, "scale": 6.0, "default": 11.0}


def get_raw_threshold(fp: str) -> float:
    if "_arp_" in fp:
        return THRESHOLDS["arp"]
    elif "_scale_" in fp:
        return THRESHOLDS["scale"]
    else:
        return THRESHOLDS["default"]


def get_refined_threshold(fp: str) -> float:
    if "_arp_" in fp:
        return REFINED_THRESHOLDS["arp"]
    elif "_scale_" in fp:
        return REFINED_THRESHOLDS["scale"]
    else:
        return REFINED_THRESHOLDS["default"]


def preprocess_sort_chords(
    notes: list[Note], tolerance: float = DEFAULT_CHORD_TOLERANCE
) -> list[Note]:
    """
    Sorts simultaneous notes by pitch to allow DTW to match chords regardless of note order.
    Returns a new list of notes where near-simultaneous notes are sorted by pitch for sequence matching.

    Args:
        notes: List of Note objects to process
        tolerance: Time window (seconds) to consider notes as part of the same chord. Default 50ms.
    """
    if not notes:
        return []

    # Sort primarily by time to ensure linear processing
    notes_time_sorted = sorted(notes, key=lambda x: x.start_time)

    result = []
    i = 0
    while i < len(notes_time_sorted):
        # Find group of notes starting within tolerance of the current note
        window_start = notes_time_sorted[i].start_time
        j = i
        chord_group = []

        while (
            j < len(notes_time_sorted)
            and (notes_time_sorted[j].start_time - window_start) <= tolerance
        ):
            chord_group.append(notes_time_sorted[j])
            j += 1

        # Sort this specific group by pitch
        chord_group.sort(key=lambda n: n.pitch)
        result.extend(chord_group)
        i = j
    return result


def preprocess_sort_chords_with_map(
    notes: list[Note], tolerance: float = DEFAULT_CHORD_TOLERANCE
) -> tuple[list[Note], list[int]]:
    """
    Sorts simultaneous notes by pitch while maintaining a mapping to original indices.

    Args:
        notes: List of Note objects to process
        tolerance: Time window (seconds) to consider notes as part of the same chord. Default 50ms.

    Returns:
        sorted_notes: The list of Note objects after sorting chords.
        original_indices: A list where original_indices[k] is the original index of the note at sorted position k.
    """
    if not notes:
        return [], []

    # Pair notes with their original index: [(Note_0, 0), (Note_1, 1), ...]
    # We sort primarily by time to ensure the window logic works linearly
    indexed_notes = sorted(enumerate(notes), key=lambda x: x[1].start_time)

    sorted_notes = []
    original_indices = []

    i = 0
    while i < len(indexed_notes):
        # Start of a potential chord group
        _, current_note = indexed_notes[i]
        window_start = current_note.start_time

        # Find all notes within the tolerance window
        j = i
        chord_group = []

        while j < len(indexed_notes):
            idx, note = indexed_notes[j]
            if (note.start_time - window_start) <= tolerance:
                chord_group.append((idx, note))
                j += 1
            else:
                break

        # Sort ONLY this specific chord group by pitch
        # x[1] is the Note object
        chord_group.sort(key=lambda x: x[1].pitch)

        # Unpack and extend result lists
        for original_idx, note in chord_group:
            sorted_notes.append(note)
            original_indices.append(original_idx)

        i = j

    return sorted_notes, original_indices


def calculate_pitch_dtw_score(
    reference_notes: list[int],
    performance_notes: list[int],
    threshold_value: float = np.inf,
    ref_id: int = -1,
    ref_title: str = "",
) -> list[AlignmentResult]:
    """
    Calculates the DTW score between two sequences of MIDI pitch values.
    Used for coarse-grain matching of performance to reference.
    Returns a list of AlignmentResult objects (without path).
    """
    sa = subsequence_alignment(reference_notes, performance_notes)
    matches = sa.best_matches()
    return_matches = []
    for match in matches:
        if match.value <= threshold_value:
            startidx, endidx = match.segment
            cost = match.value * len(reference_notes)
            return_matches.append(
                AlignmentResult(
                    cost=cost,
                    path=[],
                    perf_start=startidx,
                    perf_end=endidx,
                    ref_id=ref_id,
                    ref_title=ref_title,
                )
            )

    if not return_matches:
        return [AlignmentResult.invalid()]

    return return_matches


def calculate_note_dtw(  # noqa: C901
    reference_notes: list[Note],
    performance_notes: list[Note],
    threshold_value: float = np.inf,
    weights: dict = None,
) -> AlignmentResult:
    """
    Calculates the DTW alignment between two sequences of Note objects.
    Used for fine-grain cost calculation and alignment of performance to reference.
    Returns an AlignmentResult object containing cost, start/end indexes, and path.
    """
    # --- A. Pre-process with Mapping ---
    # We get the sorted notes for calculation, and the maps to restore original order later
    ref_notes_proc, ref_map = preprocess_sort_chords_with_map(reference_notes)
    perf_notes_proc, perf_map = preprocess_sort_chords_with_map(performance_notes)

    N = len(ref_notes_proc)
    M = len(perf_notes_proc)

    if N == 0 or M == 0:
        return AlignmentResult.invalid()

    sa = subsequence_alignment(
        [n.pitch for n in ref_notes_proc],
        [n.pitch for n in perf_notes_proc],
    )
    try:
        match = sa.best_match()
    except (IndexError, ValueError):
        return AlignmentResult.invalid()
    
    if match.value > threshold_value:
        return AlignmentResult.invalid()

    path_proc = match.path
    if not path_proc:
        return AlignmentResult.invalid()

    # Raw DTW cost (not value/len(query); callers use cost / span for thresholds)
    final_score = float(match.value) * len(reference_notes)


    path: list[tuple[int, int]] = []
    for i_proc, j_proc in path_proc:
        i = int(i_proc)
        j = int(j_proc)
        path.append((ref_map[i], perf_map[j]))

    # perf_map maps *processed* index -> *original* index. Extrema must be taken
    # in original space; do not pass those back through perf_map (that re-indexes
    # processed positions and can pick the wrong note).
    orig_perf_on_path = [p for _, p in path if p >= 0]
    if not orig_perf_on_path:
        return AlignmentResult.invalid()
    j_start = min(orig_perf_on_path)
    j_end = max(orig_perf_on_path)

    # Earliest perf note first; stable tie-break by ref index (do not sort path_proc
    # by j — that scrambles ref/perf pairings).
    path.sort(key=lambda pair: (pair[1], pair[0]))

    return AlignmentResult(
        cost=final_score, path=path, perf_start=j_start, perf_end=j_end
    )

from typing import Dict, List, Tuple

import numpy as np

from src.dtw import calculate_midi_dtw_score
from src.note import Note
from src.performance import Performance


def make_notes(pitches: List[int], start: float = 0.0, step: float = 1.0) -> List[Note]:
    notes: List[Note] = []
    t = start
    for p in pitches:
        notes.append(Note(pitch=p, start_time=t, end_time=t + step, velocity=100))
        t += step
    return notes


def test_calculate_midi_dtw_score_identical_sequences_zero_cost():
    ref = make_notes([60, 62, 64])
    perf = make_notes([60, 62, 64])

    cost, path = calculate_midi_dtw_score(ref, perf)

    # Identical sequences should give zero cost and a straight diagonal path
    assert cost == 0.0
    assert path.shape == (3, 2)
    assert np.array_equal(path, np.array([[0, 0], [1, 1], [2, 2]]))


def test_calculate_midi_dtw_score_penalizes_pitch_difference():
    ref = make_notes([60, 60])
    perf = make_notes([60, 61])

    cost_identical, _ = calculate_midi_dtw_score(ref, make_notes([60, 60]))
    cost_mismatch, _ = calculate_midi_dtw_score(ref, perf)

    assert cost_mismatch > cost_identical


def test_performance_run_dtw_analysis_uses_alignment_score(monkeypatch):
    # Create a tiny Performance and monkeypatch load_midi_notes and calculate_midi_dtw_score
    from src import performance as performance_module

    dummy_ref = make_notes([60])
    dummy_perf = make_notes([60])

    def fake_load_midi_notes(path: str) -> List[Note]:
        # Return the same list regardless of path
        if "ref" in path:
            return dummy_ref
        return dummy_perf

    def fake_calculate_midi_dtw_score(
        reference_notes: List[Note],
        performance_notes: List[Note],
        weights: Dict[str, float],
        window: int = 500,
    ) -> Tuple[float, np.ndarray]:
        # Simple fake: cost is 42.0 and path is one matched pair
        assert reference_notes == dummy_ref
        assert performance_notes == dummy_perf
        return 42.0, np.array([[0, 0]])

    monkeypatch.setattr(performance_module, "load_midi_notes", fake_load_midi_notes)
    monkeypatch.setattr(
        performance_module, "calculate_midi_dtw_score", fake_calculate_midi_dtw_score
    )

    perf = Performance("ref.mid", "perf.mid")
    perf.run_dtw_analysis()

    assert perf.alignment_score == 42.0
    assert perf.alignment_path.shape == (1, 2)



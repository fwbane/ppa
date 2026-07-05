from __future__ import annotations

import pytest

from app.alignment.base import ReferencePiece, SequenceAligner
from app.alignment.dtw_aligner import DTWSequenceAligner
from app.schemas.note import NoteEvent, SegmentBoundary
from app.services.segmentation_service import SegmentationService


def _note(note_id: str, pitch: int, onset: float, duration: float = 400.0, velocity: int = 90) -> NoteEvent:
    return NoteEvent(note_id=note_id, pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def test_coarse_align_detects_reference_segment_in_practice():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(8)]
    practice_notes = [
        _note("p-pre-1", 40, 0.0),
        _note("p-pre-2", 43, 450.0),
        _note("p-pre-3", 47, 900.0),
    ]
    practice_notes.extend(
        _note(f"p-match-{idx}", pitch=60 + idx, onset=3000.0 + (idx * 520.0))
        for idx in range(8)
    )

    aligner = DTWSequenceAligner(coarse_seed_size=6, coarse_threshold=0.35)
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[ReferencePiece(reference_id="ref-1", notes=reference_notes, title="default etude")],
    )

    assert len(boundaries) >= 1
    best = max(boundaries, key=lambda boundary: boundary.confidence_score)
    assert best.reference_id == "ref-1"
    assert 2900.0 <= best.start_time <= 3100.0
    assert best.end_time > best.start_time
    assert best.confidence_score >= 0.5


def test_coarse_align_returns_multiple_non_overlapping_matches_for_same_reference():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 400.0) for idx in range(6)]
    practice_notes = [_note("n-0", 45, 0.0), _note("n-1", 47, 500.0)]
    practice_notes.extend(
        _note(f"p-a-{idx}", pitch=60 + idx, onset=1200.0 + (idx * 420.0))
        for idx in range(6)
    )
    practice_notes.extend([_note("n-2", 50, 4100.0), _note("n-3", 52, 4400.0)])
    practice_notes.extend(
        _note(f"p-b-{idx}", pitch=60 + idx, onset=5600.0 + (idx * 430.0))
        for idx in range(6)
    )

    aligner = DTWSequenceAligner(coarse_seed_size=4, coarse_threshold=0.35)
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[ReferencePiece(reference_id="ref-repeat", notes=reference_notes, title="default run")],
    )

    starts = sorted(boundary.start_time for boundary in boundaries if boundary.reference_id == "ref-repeat")
    assert len(starts) == 2
    assert starts[0] == pytest.approx(1200.0, abs=200.0)
    assert starts[1] == pytest.approx(5600.0, abs=200.0)


def test_coarse_align_dedupes_overlapping_same_reference_candidates():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 450.0) for idx in range(7)]
    practice_notes = [_note("lead", 40, 0.0), _note("lead2", 43, 500.0)]
    practice_notes.extend(
        _note(f"p-{idx}", pitch=60 + idx, onset=2200.0 + (idx * 460.0))
        for idx in range(7)
    )
    # Slightly similar tail that can generate nearby seed matches.
    practice_notes.extend(
        [_note("tail-1", 66, 5600.0), _note("tail-2", 67, 6030.0), _note("tail-3", 68, 6490.0)]
    )

    aligner = DTWSequenceAligner(coarse_seed_size=5, coarse_threshold=0.35)
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[ReferencePiece(reference_id="ref-overlap", notes=reference_notes, title="default phrase")],
    )

    overlap_boundaries = [boundary for boundary in boundaries if boundary.reference_id == "ref-overlap"]
    assert len(overlap_boundaries) == 1
    assert overlap_boundaries[0].start_time == pytest.approx(2200.0, abs=200.0)


def test_fine_align_maps_polyphonic_notes_with_local_sorting():
    reference_notes = [
        _note("r-1", 60, 0.0),
        _note("r-2", 64, 0.0),
        _note("r-3", 67, 500.0),
        _note("r-4", 72, 1000.0),
    ]
    practice_notes = [
        _note("p-1", 64, 20.0),
        _note("p-2", 60, 0.0),
        _note("p-3", 67, 520.0),
        _note("p-4", 72, 1010.0),
    ]

    aligner = DTWSequenceAligner(local_sort_window_ms=80.0)
    mapping = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="polyphonic composition",
    )

    assert len(mapping) == 4
    # After local sorting, both chord notes should still map correctly by pitch.
    mapped_pairs = {(practice_notes[p].pitch, reference_notes[r].pitch) for p, r in mapping}
    assert (60, 60) in mapped_pairs
    assert (64, 64) in mapped_pairs
    assert (67, 67) in mapped_pairs
    assert (72, 72) in mapped_pairs


def test_coarse_align_uses_title_based_threshold_classification():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(6)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=1000.0 + (idx * 500.0)) for idx in range(6)]

    aligner = DTWSequenceAligner(
        coarse_thresholds={"arp": -1.0, "scale": -1.0, "default": 0.35},
    )
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[
            ReferencePiece(reference_id="ref-scale", notes=reference_notes, title="C major scale"),
            ReferencePiece(reference_id="ref-poly", notes=reference_notes, title="Bach prelude"),
        ],
    )

    reference_ids = {boundary.reference_id for boundary in boundaries}
    assert "ref-scale" not in reference_ids
    assert "ref-poly" in reference_ids


def test_fine_align_uses_title_based_refined_thresholds():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 400.0) for idx in range(4)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=idx * 420.0) for idx in range(4)]

    aligner = DTWSequenceAligner(refined_thresholds={"arp": -1.0, "scale": 6.0, "default": 11.0})
    rejected = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="arp exercise",
    )
    accepted = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="polyphonic piece",
    )

    assert rejected == []
    assert len(accepted) == len(reference_notes)


def test_coarse_align_accepts_measure_timing_metadata():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(8)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=1500.0 + (idx * 505.0)) for idx in range(8)]
    aligner = DTWSequenceAligner(coarse_seed_size=6, coarse_threshold=0.35)
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[
            ReferencePiece(
                reference_id="ref-timed",
                notes=reference_notes,
                title="C major scale",
                timing_metadata={"measure_starts_ms": [0.0, 2000.0, 4000.0]},
            )
        ],
    )
    assert boundaries
    assert boundaries[0].reference_id == "ref-timed"


def test_fine_align_uses_cached_measure_windows_when_available():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(8)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=2000.0 + (idx * 520.0)) for idx in range(8)]
    aligner = DTWSequenceAligner(coarse_seed_size=6, coarse_threshold=0.35)
    aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[
            ReferencePiece(
                reference_id="ref-windowed",
                notes=reference_notes,
                title="C major scale",
                timing_metadata={"measure_starts_ms": [0.0, 2000.0, 4000.0]},
            )
        ],
    )
    mapping = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="C major scale",
    )
    assert len(mapping) == len(reference_notes)


def test_segmentation_service_supports_aligner_injection_contract():
    class MockAligner(SequenceAligner):
        def __init__(self):
            self.coarse_called = False
            self.fine_called = False

        def coarse_align(self, practice_notes, reference_library):
            self.coarse_called = True
            return [
                SegmentBoundary(
                    segment_id="seg-1",
                    reference_id="ref-mock",
                    start_time=100.0,
                    end_time=600.0,
                    confidence_score=0.99,
                )
            ]

        def fine_align(self, practice_segment, reference_notes, reference_title=None):
            self.fine_called = True
            return [(0, 2), (1, 3)]

    practice_notes = [
        _note("p-1", 60, 50.0),
        _note("p-2", 62, 120.0),
        _note("p-3", 64, 300.0),
    ]
    reference_notes = [_note("r-1", 60, 0.0), _note("r-2", 62, 200.0)]

    mock_aligner = MockAligner()
    service = SegmentationService(aligner=mock_aligner)
    boundaries = service.detect_segments(
        practice_notes=practice_notes,
        references=[ReferencePiece(reference_id="ref-mock", notes=reference_notes, title="Mock")],
    )

    assert mock_aligner.coarse_called
    assert boundaries[0].reference_id == "ref-mock"

    mapping = service.align_segment_notes(
        practice_notes=practice_notes,
        segment=boundaries[0],
        reference_notes=reference_notes,
    )
    assert mock_aligner.fine_called
    assert mapping == [(1, 2), (2, 3)]

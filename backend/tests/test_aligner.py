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

    aligner = DTWSequenceAligner()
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

    aligner = DTWSequenceAligner()
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[ReferencePiece(reference_id="ref-repeat", notes=reference_notes, title="default run")],
    )

    starts = sorted(boundary.start_time for boundary in boundaries if boundary.reference_id == "ref-repeat")
    assert len(starts) == 2
    assert starts[0] == pytest.approx(1200.0, abs=200.0)
    assert starts[1] == pytest.approx(5600.0, abs=200.0)


def test_coarse_align_free_endpoints_ignore_leading_and_trailing_junk():
    """Junk notes well before/after the real match shouldn't widen the boundary (free endpoints)."""
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 400.0) for idx in range(6)]
    practice_notes = [_note("junk-1", 20, 0.0, duration=100.0), _note("junk-2", 21, 500.0, duration=100.0)]
    practice_notes.extend(_note(f"p-{idx}", pitch=60 + idx, onset=5000.0 + (idx * 410.0)) for idx in range(6))
    practice_notes.extend([_note("junk-3", 22, 15000.0, duration=100.0), _note("junk-4", 23, 15500.0, duration=100.0)])

    aligner = DTWSequenceAligner()
    boundaries = aligner.coarse_align(
        practice_notes=practice_notes,
        reference_library=[ReferencePiece(reference_id="ref-1", notes=reference_notes, title="default etude")],
    )

    assert len(boundaries) == 1
    assert boundaries[0].start_time == pytest.approx(5000.0, abs=50.0)
    assert boundaries[0].end_time < 8000.0


def test_fine_align_maps_polyphonic_notes_regardless_of_chord_note_order():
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

    aligner = DTWSequenceAligner()
    mapping = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="polyphonic composition",
    )

    assert len(mapping) == 4
    mapped_pairs = {(practice_notes[p].pitch, reference_notes[r].pitch) for p, r in mapping}
    assert (60, 60) in mapped_pairs
    assert (64, 64) in mapped_pairs
    assert (67, 67) in mapped_pairs
    assert (72, 72) in mapped_pairs


def test_fine_align_wrong_note_in_chord_does_not_derail_the_rest():
    """A chord with one wrong note should cost proportionally, not derail the whole alignment."""
    reference_notes = [
        _note("r-1", 60, 0.0),
        _note("r-2", 64, 0.0),
        _note("r-3", 67, 0.0),
        _note("r-4", 72, 500.0),
        _note("r-5", 76, 1000.0),
    ]
    practice_notes = [
        _note("p-1", 60, 0.0),
        _note("p-2", 64, 0.0),
        _note("p-3", 99, 0.0),  # wrong note instead of 67
        _note("p-4", 72, 510.0),
        _note("p-5", 76, 1010.0),
    ]

    aligner = DTWSequenceAligner()
    mapping = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="polyphonic composition",
    )

    mapped_pairs = {(practice_notes[p].pitch, reference_notes[r].pitch) for p, r in mapping}
    assert (60, 60) in mapped_pairs
    assert (64, 64) in mapped_pairs
    assert (72, 72) in mapped_pairs
    assert (76, 76) in mapped_pairs
    # The wrong note and the note it replaced are left unmatched (missed/extra), not forced together.
    assert not any(ref_note.pitch == 67 for _, r in mapping for ref_note in [reference_notes[r]])
    assert not any(practice_notes[p].pitch == 99 for p, _ in mapping)


def test_fine_align_dropped_passage_costs_one_gap_not_cascading_misalignment():
    """Skipping a couple of notes in the middle shouldn't misalign everything after it."""
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 400.0) for idx in range(6)]
    # Practice skips reference notes at index 2 and 3 entirely.
    practice_notes = [
        _note("p-0", 60, 0.0),
        _note("p-1", 61, 400.0),
        _note("p-2", 64, 1610.0),
        _note("p-3", 65, 2010.0),
    ]

    aligner = DTWSequenceAligner()
    mapping = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="polyphonic composition",
    )

    mapped_pairs = {(practice_notes[p].pitch, reference_notes[r].pitch) for p, r in mapping}
    assert (60, 60) in mapped_pairs
    assert (61, 61) in mapped_pairs
    assert (64, 64) in mapped_pairs
    assert (65, 65) in mapped_pairs
    assert not any(ref_note.pitch in (62, 63) for _, r in mapping for ref_note in [reference_notes[r]])


def test_fine_align_repeated_pitch_run_resolves_in_onset_order():
    """A fast repeated-note passage should pair up in onset order, not cross over."""
    reference_notes = [_note(f"r-{idx}", pitch=60, onset=idx * 150.0) for idx in range(4)]
    practice_notes = [_note(f"p-{idx}", pitch=60, onset=idx * 150.0) for idx in range(4)]

    aligner = DTWSequenceAligner()
    mapping = aligner.fine_align(
        practice_segment=practice_notes,
        reference_notes=reference_notes,
        reference_title="polyphonic composition",
    )

    assert len(mapping) == 4
    ordered = sorted(mapping, key=lambda pair: practice_notes[pair[0]].onset)
    ref_order = [reference_notes[r].onset for _, r in ordered]
    assert ref_order == sorted(ref_order)
    # each practice note should pair with the reference note at (approximately) the same onset
    for practice_idx, ref_idx in ordered:
        assert abs(practice_notes[practice_idx].onset - reference_notes[ref_idx].onset) < 1e-6


def test_coarse_align_uses_title_based_threshold_classification():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(6)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=1000.0 + (idx * 500.0)) for idx in range(6)]

    aligner = DTWSequenceAligner(
        min_average_score_overrides={"arp": 2.0, "scale": 2.0, "default": 0.3},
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

    aligner = DTWSequenceAligner(fine_min_average_score_overrides={"arp": 2.0, "scale": 2.0, "default": 0.25})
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

        def fine_align(self, practice_segment, reference_notes, reference_title=None, reference_pattern_family=None):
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


def test_coarse_align_short_incidental_fragment_does_not_outrank_full_match():
    """A short coincidental fragment of one reference must not outrank (or
    even survive alongside) a genuine full-length match of another.

    Regression for the coverage bug: before coverage-weighting, a 3-of-20
    chord fragment scored a perfect per-chord average and produced a
    confidence-1.0 boundary, burying real full matches. See
    ``coarse_min_reference_coverage`` in ``dtw_aligner``.
    """
    full_ref = [_note(f"f-{i}", pitch=60 + i, onset=i * 400.0) for i in range(20)]
    other_ref = [_note(f"o-{i}", pitch=40 + i, onset=i * 400.0) for i in range(20)]
    practice = [_note(f"p-{i}", pitch=60 + i, onset=i * 400.0) for i in range(20)]
    # Only 3 of other_ref's 20 chords appear -> coverage 0.15, below the floor.
    practice += [_note(f"q-{i}", pitch=40 + i, onset=12000.0 + i * 400.0) for i in range(3)]

    boundaries = DTWSequenceAligner().coarse_align(
        practice_notes=practice,
        reference_library=[
            ReferencePiece(reference_id="full", notes=full_ref, title="full etude"),
            ReferencePiece(reference_id="other", notes=other_ref, title="other etude"),
        ],
    )
    found = {b.reference_id for b in boundaries}
    assert "full" in found
    assert "other" not in found  # incidental 15% fragment filtered by the coverage floor


def test_coarse_align_confidence_scales_with_reference_coverage():
    """Confidence reflects how much of the reference was matched: a cleanly
    played first-half should land near 0.5, not 1.0."""
    ref = [_note(f"r-{i}", pitch=60 + i, onset=i * 400.0) for i in range(20)]
    practice = [_note(f"p-{i}", pitch=60 + i, onset=i * 400.0) for i in range(10)]  # first 10/20

    boundaries = DTWSequenceAligner().coarse_align(
        practice_notes=practice,
        reference_library=[ReferencePiece(reference_id="ref", notes=ref, title="etude")],
    )
    assert len(boundaries) == 1
    assert 0.4 <= boundaries[0].confidence_score <= 0.65


def test_reference_class_prefers_pattern_family_over_title():
    aligner = DTWSequenceAligner()
    assert aligner._reference_class("Harp Etude", "major_scale") == "scale"
    assert aligner._reference_class("Harp Etude", "major_arp") == "arp"
    assert aligner._reference_class("C major scale", "major_arp") == "arp"
    assert aligner._reference_class("Harp Etude", "some_future_family") == "default"


def test_reference_class_falls_back_to_title_without_family():
    aligner = DTWSequenceAligner()
    assert aligner._reference_class("Harp Etude") == "arp"
    assert aligner._reference_class("C major scale", None) == "scale"
    assert aligner._reference_class("Bach prelude", None) == "default"


def test_coarse_align_uses_pattern_family_for_threshold():
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(8)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=idx * 520.0) for idx in range(8)]
    aligner = DTWSequenceAligner(min_average_score_overrides={"arp": 99.0, "scale": 99.0, "default": 0.0})

    def detected(title, family):
        piece = ReferencePiece(reference_id="r", notes=reference_notes, title=title, pattern_family=family)
        return bool(aligner.coarse_align(practice_notes=practice_notes, reference_library=[piece]))

    assert detected("Bach prelude", "major_arp") is False
    assert detected("Bach prelude", None) is True
    assert detected("Harp Etude", "unknown_family") is True


def test_coarse_and_fine_align_classify_keyword_free_drill_title_the_same():
    """A drill whose title carries no "arp"/"scale" keyword gets the family's
    class in both passes, so coarse and fine apply the same strictness."""
    reference_notes = [_note(f"r-{idx}", pitch=60 + idx, onset=idx * 500.0) for idx in range(8)]
    practice_notes = [_note(f"p-{idx}", pitch=60 + idx, onset=idx * 520.0) for idx in range(8)]
    strict_for_drills = {"arp": 99.0, "scale": 99.0, "default": 0.0}
    aligner = DTWSequenceAligner(
        min_average_score_overrides=strict_for_drills,
        fine_min_average_score_overrides=strict_for_drills,
    )

    def coarse(family):
        piece = ReferencePiece(reference_id="r", notes=reference_notes, title="Warm-up 3", pattern_family=family)
        return bool(aligner.coarse_align(practice_notes=practice_notes, reference_library=[piece]))

    def fine(family):
        return bool(
            aligner.fine_align(
                practice_segment=practice_notes,
                reference_notes=reference_notes,
                reference_title="Warm-up 3",
                reference_pattern_family=family,
            )
        )

    for family in ("major_scale", "major_arp"):
        assert coarse(family) is False
        assert fine(family) is False
    assert coarse(None) is True
    assert fine(None) is True


def test_segmentation_service_passes_pattern_family_to_fine_align():
    class RecordingAligner(DTWSequenceAligner):
        def fine_align(self, practice_segment, reference_notes, reference_title=None, reference_pattern_family=None):
            self.seen = (reference_title, reference_pattern_family)
            return []

    aligner = RecordingAligner()
    SegmentationService(aligner=aligner).align_segment_notes(
        practice_notes=[_note("p-1", 60, 100.0)],
        segment=SegmentBoundary(
            segment_id="seg-1", reference_id="r", start_time=0.0, end_time=500.0, confidence_score=1.0
        ),
        reference_notes=[_note("r-1", 60, 0.0)],
        reference_title="Warm-up 3",
        reference_pattern_family="major_arp",
    )
    assert aligner.seen == ("Warm-up 3", "major_arp")


def test_every_catalog_family_maps_to_a_drill_class():
    """_reference_class keys on the family-name suffix; a new catalog family
    that fits neither suffix would silently lose the stricter drill thresholds."""
    from app.alignment.pattern_catalog import FAMILIES

    aligner = DTWSequenceAligner()
    for family in FAMILIES:
        assert aligner._reference_class(None, family.name) in ("arp", "scale"), family.name

"""Segmentation orchestration built on pluggable aligners."""

from __future__ import annotations

from app.alignment.base import ReferencePiece, SequenceAligner
from app.alignment.dtw_aligner import DTWSequenceAligner
from app.schemas.note import NoteEvent, SegmentBoundary


class SegmentationService:
    """Coordinate coarse and fine alignment workflows."""

    def __init__(self, aligner: SequenceAligner | None = None):
        self.aligner = aligner or DTWSequenceAligner()

    def detect_segments(
        self,
        practice_notes: list[NoteEvent],
        references: list[ReferencePiece],
    ) -> list[SegmentBoundary]:
        return self.aligner.coarse_align(practice_notes=practice_notes, reference_library=references)

    def align_segment_notes(
        self,
        practice_notes: list[NoteEvent],
        segment: SegmentBoundary,
        reference_notes: list[NoteEvent],
        reference_title: str | None = None,
        reference_pattern_family: str | None = None,
    ) -> list[tuple[int, int]]:
        segment_pairs = [
            (idx, note)
            for idx, note in enumerate(practice_notes)
            if segment.start_time <= note.onset <= segment.end_time
        ]
        if not segment_pairs:
            return []

        local_notes = [note for _, note in segment_pairs]
        local_mapping = self.aligner.fine_align(
            practice_segment=local_notes,
            reference_notes=reference_notes,
            reference_title=reference_title,
            reference_pattern_family=reference_pattern_family,
        )

        # Convert segment-local note indexes back to practice-global indexes.
        global_mapping: list[tuple[int, int]] = []
        for local_idx, ref_idx in local_mapping:
            if local_idx < 0 or local_idx >= len(segment_pairs):
                continue
            global_mapping.append((segment_pairs[local_idx][0], ref_idx))
        return global_mapping

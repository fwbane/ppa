"""Pluggable sequence aligner interfaces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.schemas.note import NoteEvent, SegmentBoundary


@dataclass(frozen=True)
class ReferencePiece:
    """In-memory reference piece used during coarse alignment."""

    reference_id: str
    notes: list[NoteEvent]
    title: str | None = None
    timing_metadata: dict[str, object] | None = None
    # Name from pattern_catalog.FAMILIES_BY_NAME for materialized drills; None
    # for ordinary pieces, which fall back to title-based classification.
    pattern_family: str | None = None


class SequenceAligner(ABC):
    """Interface for coarse and fine sequence alignment algorithms."""

    @abstractmethod
    def coarse_align(
        self,
        practice_notes: list[NoteEvent],
        reference_library: list[ReferencePiece],
    ) -> list[SegmentBoundary]:
        """Return candidate coarse segment boundaries across references."""

    @abstractmethod
    def fine_align(
        self,
        practice_segment: list[NoteEvent],
        reference_notes: list[NoteEvent],
        reference_title: str | None = None,
        reference_pattern_family: str | None = None,
    ) -> list[tuple[int, int]]:
        """Return note index pairs mapping practice to reference notes."""

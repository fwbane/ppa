"""SQLAlchemy ORM models for persistence layer."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _generate_id() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    """Declarative base for all ORM tables."""


class ReferencePiece(Base):
    __tablename__ = "reference_pieces"
    __table_args__ = (
        UniqueConstraint("file_sha256", name="uq_reference_pieces_file_sha256"),
        Index("ix_reference_pieces_seed_version", "seed_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_generate_id)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    composer: Mapped[str] = mapped_column(String(255), nullable=False)
    filename: Mapped[str | None] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    coarse_seed_signature: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    timing_metadata: Mapped[dict | None] = mapped_column(JSON)
    seed_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # NULL for real repertoire (Bach, Beethoven, ...). Set only for a row that
    # was materialized from a recognized scale/arpeggio interval pattern
    # rather than ingested from a hand-authored MIDI file -- see
    # app.services.pattern_reference_service.resolve_pattern_reference.
    # Indexed because resolution filters on it directly on every practice
    # upload that contains a drill.
    pattern_family: Mapped[str | None] = mapped_column(String(64), index=True)
    # Keys: tonic_pc, start_pitch, octaves, repeat_apex, tail_trim -- exactly
    # the parameters synthesize_pattern_notes needs to reproduce this row's
    # notes. Kept as one JSON blob rather than five columns because these are
    # write-once, read-together, and only ever filtered via JSON path
    # expressions in resolve_pattern_reference's smallest-covering-row query.
    pattern_params: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    # Rolled-up AggregateStats pooled across every segment that plays this
    # reference, across every practice. Computed once whenever a segment
    # referencing this piece changes (see practices.py's
    # _recompute_reference_aggregate_stats) and read as-is thereafter.
    aggregate_stats: Mapped[dict | None] = mapped_column(JSON)
    # Per-(reference_id, ref_note_index) historical error rollups -- one dict
    # per matched reference note, shaped like HistoricalNoteAverage. Computed
    # once whenever a segment referencing this piece changes (see
    # practices.py's _recompute_reference_note_averages) and read as-is
    # thereafter, same precompute-on-write pattern as aggregate_stats.
    note_averages: Mapped[list | None] = mapped_column(JSON)

    notes: Mapped[list["ReferenceNote"]] = relationship(
        back_populates="reference",
        cascade="all, delete-orphan",
    )
    segments: Mapped[list["Segment"]] = relationship(back_populates="reference")


class PracticeSession(Base):
    __tablename__ = "practice_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_generate_id)
    performed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    audio_url: Mapped[str | None] = mapped_column(String(1024))
    # SHA-256 of the uploaded file's bytes; used to reject duplicate uploads.
    file_sha256: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    # Analysis lifecycle: 'processing' while the background analysis runs
    # after upload, then 'ready' or 'failed' (with error_message).
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready", server_default="ready")
    error_message: Mapped[str | None] = mapped_column(String(1024))
    # Rolled-up AggregateStats pooled across every segment's performance
    # notes, computed once whenever segments change (see practices.py's
    # _recompute_practice_aggregate_stats) and read as-is thereafter.
    aggregate_stats: Mapped[dict | None] = mapped_column(JSON)

    segments: Mapped[list["Segment"]] = relationship(
        back_populates="practice",
        cascade="all, delete-orphan",
    )


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_generate_id)
    practice_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("practice_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    reference_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("reference_pieces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_score: Mapped[float | None] = mapped_column(Float)
    # Rolled-up AggregateStats (see app.schemas.note), computed once when
    # this segment's PerformanceNote rows are (re)persisted and read as-is
    # thereafter -- callers should never recompute this on retrieval.
    aggregate_stats: Mapped[dict | None] = mapped_column(JSON)

    practice: Mapped[PracticeSession] = relationship(back_populates="segments")
    reference: Mapped[ReferencePiece] = relationship(back_populates="segments")
    performance_notes: Mapped[list["PerformanceNote"]] = relationship(
        back_populates="segment",
        cascade="all, delete-orphan",
    )


class ReferenceNote(Base):
    __tablename__ = "reference_notes"
    __table_args__ = (
        UniqueConstraint("reference_id", "note_index", name="uq_reference_notes_reference_note_index"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_generate_id)
    reference_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("reference_pieces.id", ondelete="CASCADE"),
        nullable=False,
    )
    note_index: Mapped[int] = mapped_column(Integer, nullable=False)
    pitch: Mapped[int] = mapped_column(Integer, nullable=False)
    onset: Mapped[float] = mapped_column(Float, nullable=False)
    duration: Mapped[float] = mapped_column(Float, nullable=False)
    velocity: Mapped[int] = mapped_column(Integer, nullable=False)
    cluster_id: Mapped[int | None] = mapped_column(Integer)
    # Score-only fields, NULL for references ingested from MIDI. Beats are
    # quarter notes from the start of the score; ``ornament`` is the MusicXML
    # sign on the note (see app.services.score_import).
    onset_beat: Mapped[float | None] = mapped_column(Float)
    duration_beat: Mapped[float | None] = mapped_column(Float)
    voice: Mapped[int | None] = mapped_column(Integer)
    # Piano staff: 1 = right hand, 2 = left. Also set on hands-together drills.
    staff: Mapped[int | None] = mapped_column(Integer)
    ornament: Mapped[str | None] = mapped_column(String(32))
    arpeggiated: Mapped[bool | None] = mapped_column(Boolean)

    reference: Mapped[ReferencePiece] = relationship(back_populates="notes")


class PerformanceNote(Base):
    __tablename__ = "performance_notes"
    __table_args__ = (
        Index("ix_performance_notes_segment_onset", "segment_id", "onset"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_generate_id)
    segment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("segments.id", ondelete="CASCADE"),
        nullable=False,
    )
    pitch: Mapped[int] = mapped_column(Integer, nullable=False)
    onset: Mapped[float] = mapped_column(Float, nullable=False)
    duration: Mapped[float] = mapped_column(Float, nullable=False)
    velocity: Mapped[int] = mapped_column(Integer, nullable=False)

    mapped_ref_note_index: Mapped[int | None] = mapped_column(Integer)
    # Set (with mapped_ref_note_index NULL) when this note is a further attack
    # of the ornament written on that reference note, e.g. within a trill.
    ornament_ref_note_index: Mapped[int | None] = mapped_column(Integer)
    expected_start_time: Mapped[float | None] = mapped_column(Float)
    cluster_id: Mapped[int | None] = mapped_column(Integer)
    signed_timing_error: Mapped[float | None] = mapped_column(Float)
    pitch_mismatch_error: Mapped[float | None] = mapped_column(Float)
    duration_error: Mapped[float | None] = mapped_column(Float)
    dynamic_jerkiness: Mapped[float | None] = mapped_column(Float)
    tempo_evenness: Mapped[float | None] = mapped_column(Float)
    tempo_ratio_delta: Mapped[float | None] = mapped_column(Float)
    velocity_deviation: Mapped[float | None] = mapped_column(Float)
    chord_offset: Mapped[float | None] = mapped_column(Float)
    error_cost: Mapped[float | None] = mapped_column(Float)

    segment: Mapped[Segment] = relationship(back_populates="performance_notes")

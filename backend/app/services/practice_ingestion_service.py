"""Practice ingestion: segmentation, alignment and aggregate-stat persistence.

Shared by the upload route and the directory-ingest script so both run the
same flow.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.alignment.base import ReferencePiece as AlignerReferencePiece
from app.alignment.ornament_matching import match_ornaments
from app.alignment.pattern_matching import detect_patterns
from app.db.models import PerformanceNote, PracticeSession, ReferenceNote, ReferencePiece, Segment
from app.repositories.reference_repository import ReferenceRepository
from app.schemas.note import AggregateStats, AlignedNote, NoteEvent, SegmentBoundary
from app.services.midi_processor import MidiProcessingError, MidiProcessor
from app.services.pattern_reference_service import resolve_pattern_reference
from app.services.performance_analyzer import PerformanceAnalyzer, ReferenceLayout
from app.services.segmentation_service import SegmentationService

logger = logging.getLogger(__name__)

# Segments recognizing different references (e.g. a piece's right- and
# left-hand arpeggio, which share most of their notes) whose time spans
# overlap by at least this fraction of the shorter segment's duration are
# treated as the same recognized event -- see consolidate_overlapping_recognitions.
_CROSS_REFERENCE_OVERLAP_RATIO = 0.8

_MAX_UNMATCHED_EDGE_NOTES = 12

segmentation_service = SegmentationService()
performance_analyzer = PerformanceAnalyzer()


def analyze_practice(db: Session, *, practice: PracticeSession, notes: list[NoteEvent]) -> int:
    """Detect segments in ``notes``, persist them with metrics and roll up stats.

    Returns the number of segments persisted and kept after consolidation.
    Does not commit.
    """
    references = db.scalars(select(ReferencePiece).order_by(ReferencePiece.created_at.asc())).all()
    aligner_library = [
        AlignerReferencePiece(
            reference_id=reference.id,
            notes=to_reference_events(reference.notes),
            title=reference.title,
            timing_metadata=reference.timing_metadata,
            pattern_family=reference.pattern_family,
        )
        for reference in references
        if reference.notes
    ]
    boundaries = detect_piece_boundaries(notes, aligner_library)
    boundaries.extend(pattern_boundaries(db=db, practice_notes=notes))
    boundaries.sort(key=lambda boundary: (boundary.start_time, -boundary.confidence_score))
    reference_by_id = {reference.id: reference for reference in db.scalars(select(ReferencePiece)).all()}
    seen_boundaries: set[tuple[str, float, float]] = set()
    touched_reference_ids: set[str] = set()
    persisted = 0
    for boundary in boundaries:
        boundary_key = (
            boundary.reference_id,
            round(boundary.start_time, 3),
            round(boundary.end_time, 3),
        )
        if boundary_key in seen_boundaries:
            continue
        seen_boundaries.add(boundary_key)
        touched_reference_ids.add(boundary.reference_id)
        persist_segment_with_metrics(
            db=db,
            practice=practice,
            practice_notes=notes,
            boundary=boundary,
            reference_notes=reference_notes_for_id(db, boundary.reference_id),
            reference_title=(
                reference_by_id[boundary.reference_id].title
                if boundary.reference_id in reference_by_id
                else None
            ),
            reference_timing_metadata=(
                reference_by_id[boundary.reference_id].timing_metadata
                if boundary.reference_id in reference_by_id
                else None
            ),
            reference_pattern_family=(
                reference_by_id[boundary.reference_id].pattern_family
                if boundary.reference_id in reference_by_id
                else None
            ),
        )
        persisted += 1

    dropped_segment_count = consolidate_overlapping_recognitions(db=db, practice=practice)

    recompute_practice_aggregate_stats(db=db, practice=practice)
    for reference_id in touched_reference_ids:
        recompute_reference_aggregate_stats(db=db, reference_id=reference_id)
        recompute_reference_note_averages(db=db, reference_id=reference_id)
    return persisted - dropped_segment_count


def detect_piece_boundaries(
    notes: list[NoteEvent],
    library: list[AlignerReferencePiece],
) -> list[SegmentBoundary]:
    """Recognize pieces, ending each take where its playing actually stops.

    A take abandoned halfway tends to be reported as running on into whatever
    was played next. Each boundary is cut back to its aligned notes, and what
    was cut off is searched once more as material of its own.
    """
    piece_by_id = {piece.reference_id: piece for piece in library}
    found = segmentation_service.detect_segments(notes, library)
    result: list[SegmentBoundary] = []
    leftovers: list[tuple[float, float]] = []
    for boundary in found:
        trimmed = _trim_to_aligned(boundary, notes, piece_by_id[boundary.reference_id])
        result.append(trimmed)
        if trimmed.start_time > boundary.start_time:
            leftovers.append((boundary.start_time, trimmed.start_time))
        if trimmed.end_time < boundary.end_time:
            next_start = min(
                (other.start_time for other in found if other.start_time >= boundary.end_time),
                default=float("inf"),
            )
            leftovers.append((trimmed.end_time, next_start))

    for start, end in leftovers:
        rest = [note for note in notes if start < note.onset < end]
        for boundary in segmentation_service.detect_segments(rest, library) if rest else []:
            result.append(_trim_to_aligned(boundary, notes, piece_by_id[boundary.reference_id]))
    return result


def _trim_to_aligned(
    boundary: SegmentBoundary,
    notes: list[NoteEvent],
    piece: AlignerReferencePiece,
) -> SegmentBoundary:
    """Cut ``boundary`` at the ends the aligner judged unplayed, if any."""
    mapping = segmentation_service.align_segment_notes(
        practice_notes=notes,
        segment=boundary,
        reference_notes=piece.notes,
        reference_title=piece.title,
        reference_pattern_family=piece.pattern_family,
    )
    if not mapping:
        return boundary
    aligned = [notes[practice_idx] for practice_idx, _ in mapping]
    inside = [note.onset for note in notes if boundary.start_time <= note.onset <= boundary.end_time]
    first, last = min(note.onset for note in aligned), max(note.onset for note in aligned)
    start, end = boundary.start_time, boundary.end_time
    # A few unmatched notes at the edge are part of the take (a wrong start, a
    # closing trill); a longer run of them is something else.
    if sum(onset < first for onset in inside) > _MAX_UNMATCHED_EDGE_NOTES:
        start = round(first, 3)
    if sum(onset > last for onset in inside) > _MAX_UNMATCHED_EDGE_NOTES:
        end = round(last, 3)
    return boundary.model_copy(update={"start_time": start, "end_time": max(end, start + 1.0)})


INTERRUPTED_BY_RESTART_MESSAGE = "Interrupted by server restart"


def fail_interrupted_practices(db: Session) -> int:
    """Mark practices left in 'processing' (by a crash or restart) as 'failed'.

    Analysis runs in a background task inside the server process, so on
    startup nothing can still be working on such a row. Does not commit.
    Returns the number of rows changed.
    """
    result = db.execute(
        update(PracticeSession)
        .where(PracticeSession.status == "processing")
        .values(status="failed", error_message=INTERRUPTED_BY_RESTART_MESSAGE)
    )
    return int(result.rowcount or 0)


def persist_segment_with_metrics(
    *,
    db: Session,
    practice: PracticeSession,
    practice_notes: list[NoteEvent],
    boundary: SegmentBoundary,
    reference_notes: list[NoteEvent],
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
    reference_pattern_family: str | None = None,
) -> Segment:
    segment = Segment(
        practice_id=practice.id,
        reference_id=boundary.reference_id,
        start_time=boundary.start_time,
        end_time=boundary.end_time,
        confidence_score=boundary.confidence_score,
    )
    db.add(segment)
    db.flush()

    recompute_and_persist_performance_notes(
        db=db,
        segment=segment,
        practice_notes=practice_notes,
        boundary=boundary,
        reference_notes=reference_notes,
        reference_title=reference_title,
        reference_timing_metadata=reference_timing_metadata,
        reference_pattern_family=reference_pattern_family,
    )
    return segment


def recompute_and_persist_performance_notes(
    *,
    db: Session,
    segment: Segment,
    practice_notes: list[NoteEvent],
    boundary: SegmentBoundary,
    reference_notes: list[NoteEvent],
    reference_title: str | None = None,
    reference_timing_metadata: dict[str, object] | None = None,
    reference_pattern_family: str | None = None,
) -> None:
    """(Re)compute alignment for ``segment`` and persist its PerformanceNote rows.

    Assumes any previously-persisted PerformanceNote rows for this segment
    have already been cleared by the caller (fresh segments have none).
    """
    mapping = segmentation_service.align_segment_notes(
        practice_notes=practice_notes,
        segment=boundary,
        reference_notes=reference_notes,
        reference_title=reference_title,
        reference_pattern_family=reference_pattern_family,
    )
    ornament_map = match_segment_ornaments(
        practice_notes=practice_notes,
        boundary=boundary,
        reference_notes=reference_notes,
        mapping=mapping,
        ornaments=reference_ornaments(db, boundary.reference_id),
    )
    timing_summary: dict[str, float | None] = {}
    aligned_notes = performance_analyzer.calculate_note_metrics(
        practice_notes=practice_notes,
        reference_notes=reference_notes,
        alignment_map=mapping,
        reference_title=reference_title,
        reference_timing_metadata=reference_timing_metadata,
        segment_start=boundary.start_time,
        segment_end=boundary.end_time,
        ornament_map=ornament_map,
        timing_summary=timing_summary,
        layout=reference_layout(db, boundary.reference_id),
    )
    # Roll up the aggregate stats once, here, and persist them on the segment
    # -- callers (the practice detail response, the session table, etc.)
    # read this back as-is rather than recomputing per request.
    segment.aggregate_stats = performance_analyzer.aggregate_performance_stats(
        aligned_notes,
        reference_notes=reference_notes,
    ).model_dump() | timing_summary
    for note in aligned_notes:
        db.add(
            PerformanceNote(
                segment_id=segment.id,
                pitch=note.pitch,
                onset=note.onset,
                duration=note.duration,
                velocity=note.velocity,
                mapped_ref_note_index=note.ref_note_index,
                ornament_ref_note_index=note.ornament_ref_note_index,
                expected_start_time=note.expected_start_time,
                cluster_id=note.cluster_id,
                signed_timing_error=note.signed_timing_error,
                pitch_mismatch_error=note.pitch_mismatch_error,
                duration_error=note.duration_error,
                dynamic_jerkiness=note.dynamic_jerkiness,
                tempo_evenness=note.tempo_evenness,
                tempo_ratio_delta=note.tempo_ratio_delta,
                velocity_deviation=note.velocity_deviation,
                chord_offset=note.chord_offset,
                error_cost=note.error_cost,
            )
        )


def pattern_boundaries(*, db: Session, practice_notes: list[NoteEvent]) -> list[SegmentBoundary]:
    """Identify scale/arpeggio drills by interval pattern rather than by
    matching against one hand-authored reference file per key.

    A drill is fully described by its relative interval sequence (see
    ``app.alignment.pattern_catalog``), so one linear scan recognizes every
    key, start-octave and hand at once -- including combinations no reference
    file exists for, which ``resolve_pattern_reference`` then materializes on
    demand. Measured on the Tier-1 manifest file this matches the
    per-reference DP search's 12/12 identification with zero false positives
    across the 27 repertoire references, in ~80ms rather than ~6.7s.

    Emitted as ordinary ``SegmentBoundary`` candidates alongside
    ``detect_segments``' output rather than replacing it, so the existing
    confidence-ranked dedupe (``consolidate_overlapping_recognitions``) still
    arbitrates when both paths recognize the same span. That keeps the two
    identification strategies comparable on real uploads while the DP path
    remains the safety net.
    """
    boundaries: list[SegmentBoundary] = []
    for match in detect_patterns(practice_notes):
        reference = resolve_pattern_reference(db, match)
        boundaries.append(
            SegmentBoundary(
                reference_id=reference.id,
                start_time=round(match.start_time, 3),
                end_time=round(max(match.end_time, match.start_time + 1.0), 3),
                confidence_score=round(min(max(match.confidence, 0.0), 1.0), 4),
            )
        )
    return boundaries


def consolidate_overlapping_recognitions(*, db: Session, practice: PracticeSession) -> int:
    """Drop lower-quality segments whose time span (mostly) overlaps a
    higher-quality segment recognizing a different reference.

    Some reference pieces share the large majority of their notes (e.g. a
    piece's right- and left-hand arpeggio references), so a single played
    passage can score as a match against more than one of them. Once every
    candidate has been persisted with its confidence and alignment cost,
    keep only the best-scoring segment per overlapping span: highest
    confidence, breaking ties on lowest alignment cost.

    Returns the number of segments dropped.
    """
    segments = db.scalars(select(Segment).where(Segment.practice_id == practice.id)).all()
    if len(segments) < 2:
        return 0

    ordered = sorted(segments, key=segment_consolidation_key)
    kept: list[Segment] = []
    dropped = 0
    for candidate in ordered:
        if any(segments_mostly_overlap(candidate, other) for other in kept):
            db.delete(candidate)
            dropped += 1
            continue
        kept.append(candidate)

    if dropped:
        db.flush()
    return dropped


def segment_consolidation_key(segment: Segment) -> tuple[float, float, float, float]:
    confidence = segment.confidence_score if segment.confidence_score is not None else 0.0
    alignment_cost = (segment.aggregate_stats or {}).get("alignment_cost")
    if alignment_cost is None:
        alignment_cost = float("inf")
    return (-confidence, alignment_cost, segment.start_time, segment.end_time)


def segments_mostly_overlap(first: Segment, second: Segment) -> bool:
    overlap = min(first.end_time, second.end_time) - max(first.start_time, second.start_time)
    if overlap <= 0:
        return False
    shorter_duration = min(first.end_time - first.start_time, second.end_time - second.start_time)
    if shorter_duration <= 0:
        return False
    return (overlap / shorter_duration) >= _CROSS_REFERENCE_OVERLAP_RATIO


def recompute_practice_aggregate_stats(*, db: Session, practice: PracticeSession) -> None:
    """Roll up AggregateStats across every segment's performance notes for
    ``practice`` and persist it on the practice row.

    Called once from each of the segment-mutating endpoints above
    (upload, add, update, delete) -- list_practices reads this back as-is
    rather than re-aggregating raw notes on every request.
    """
    db.flush()
    perf_notes = performance_notes_for_practice(db, practice.id)
    segments = db.scalars(select(Segment).where(Segment.practice_id == practice.id)).all()
    practice.aggregate_stats = (
        performance_analyzer.aggregate_performance_stats(
            perf_notes,
            segment_stats=segment_stats_for(segments),
        ).model_dump()
        if perf_notes
        else None
    )


def recompute_reference_aggregate_stats(*, db: Session, reference_id: str) -> None:
    """Roll up AggregateStats across every segment that plays this reference,
    across every practice, and persist it on the reference row.

    Called from the same segment-mutating endpoints as
    recompute_practice_aggregate_stats above -- list_references reads this
    back as-is rather than re-aggregating raw notes on every request.
    """
    db.flush()
    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        return
    perf_notes = performance_notes_for_reference(db, reference_id)
    segments = db.scalars(select(Segment).where(Segment.reference_id == reference_id)).all()
    reference.aggregate_stats = (
        performance_analyzer.aggregate_performance_stats(
            perf_notes,
            segment_stats=segment_stats_for(segments),
        ).model_dump()
        if perf_notes
        else None
    )


def segment_stats_for(segments: list[Segment]) -> list[AggregateStats]:
    """Persisted per-segment AggregateStats, skipping segments that have none."""
    return [AggregateStats(**segment.aggregate_stats) for segment in segments if segment.aggregate_stats]


def recompute_reference_note_averages(*, db: Session, reference_id: str) -> None:
    """Roll up per-(reference_id, ref_note_index) historical error averages
    and persist them on the reference row.

    Called from the same segment-mutating endpoints as
    recompute_reference_aggregate_stats above -- get_reference_detail reads
    this back as-is rather than re-aggregating raw notes on every request.
    """
    db.flush()
    reference = db.get(ReferencePiece, reference_id)
    if reference is None:
        return
    reference.note_averages = ReferenceRepository(db).get_historical_note_averages(reference_id)


_FILENAME_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?!\d)")


def parse_date_from_filename(filename: str) -> datetime | None:
    """Extract a leading YYYYMMDD date from a filename, e.g. ``20250202_practice.mid``."""
    match = _FILENAME_DATE_RE.match(filename)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        return None


def infer_performed_at(
    filename: str,
    client_modified_at: float | None,
    *,
    file_created_at: float | None = None,
) -> datetime:
    """Best-effort practice date: filename, then browser file mtime, then file
    creation time, then upload time.

    A date written in the filename wins because copying a file, or checking it
    out of git, resets its mtime.

    Upload time (the default if no other source is available/valid) is
    almost never the actual practice date -- it's just when the file
    happened to be uploaded to this app.
    """
    from_filename = parse_date_from_filename(filename)
    if from_filename is not None:
        return from_filename

    if client_modified_at:
        try:
            from_mtime = datetime.fromtimestamp(client_modified_at / 1000.0, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            from_mtime = None
        if from_mtime is not None and 1990 <= from_mtime.year <= datetime.now(timezone.utc).year + 1:
            return from_mtime

    if file_created_at:
        try:
            from_created = datetime.fromtimestamp(file_created_at, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            from_created = None
        if from_created is not None and 1990 <= from_created.year <= datetime.now(timezone.utc).year + 1:
            return from_created

    return datetime.now(timezone.utc)


def read_practice_notes(practice: PracticeSession) -> list[NoteEvent]:
    if not practice.audio_url:
        return []
    midi_path = Path(practice.audio_url)
    if not midi_path.exists():
        return []
    try:
        return MidiProcessor(str(midi_path)).extract_notes()
    except MidiProcessingError:
        return []



def to_reference_events(reference_notes: list[ReferenceNote]) -> list[NoteEvent]:
    return [
        NoteEvent(
            note_id=f"ref-{note.note_index}",
            pitch=note.pitch,
            onset=note.onset,
            duration=note.duration,
            velocity=note.velocity,
        )
        for note in sorted(reference_notes, key=lambda item: item.note_index)
    ]


def reference_notes_for_id(db: Session, reference_id: str) -> list[NoteEvent]:
    rows = db.scalars(
        select(ReferenceNote)
        .where(ReferenceNote.reference_id == reference_id)
        .order_by(ReferenceNote.note_index.asc())
    ).all()
    return to_reference_events(rows)


def reference_ornaments(db: Session, reference_id: str) -> dict[int, str]:
    """Ornament signs by note index; empty for references without a score."""
    rows = db.execute(
        select(ReferenceNote.note_index, ReferenceNote.ornament)
        .where(ReferenceNote.reference_id == reference_id)
        .where(ReferenceNote.ornament.is_not(None))
    ).all()
    return {int(index): sign for index, sign in rows}


def reference_layout(db: Session, reference_id: str) -> ReferenceLayout:
    """Voices, hands and written arpeggios; empty for references without a score."""
    rows = db.execute(
        select(ReferenceNote.note_index, ReferenceNote.voice, ReferenceNote.staff, ReferenceNote.arpeggiated)
        .where(ReferenceNote.reference_id == reference_id)
        .where(ReferenceNote.voice.is_not(None))
    ).all()
    return ReferenceLayout(
        voices={index: (staff, voice) for index, voice, staff, _ in rows},
        staves={index: staff for index, _, staff, _ in rows if staff is not None},
        arpeggiated=frozenset(index for index, _, _, arpeggiated in rows if arpeggiated),
    )


def match_segment_ornaments(
    *,
    practice_notes: list[NoteEvent],
    boundary: SegmentBoundary,
    reference_notes: list[NoteEvent],
    mapping: list[tuple[int, int]],
    ornaments: dict[int, str],
) -> dict[int, int]:
    """``match_ornaments`` limited to the segment, in practice-global indices."""
    if not ornaments or not mapping:
        return {}
    inside = [
        idx for idx, note in enumerate(practice_notes) if boundary.start_time <= note.onset <= boundary.end_time
    ]
    local_by_global = {global_idx: local_idx for local_idx, global_idx in enumerate(inside)}
    assigned = match_ornaments(
        [practice_notes[idx] for idx in inside],
        reference_notes,
        [(local_by_global[practice_idx], ref_idx) for practice_idx, ref_idx in mapping],
        ornaments,
    )
    return {inside[local_idx]: ref_idx for local_idx, ref_idx in assigned.items()}


def performance_row_to_aligned(row: PerformanceNote) -> AlignedNote:
    return AlignedNote(
        note_id=row.id,
        pitch=row.pitch,
        onset=row.onset,
        duration=row.duration,
        velocity=row.velocity,
        ref_note_index=row.mapped_ref_note_index,
        ornament_ref_note_index=row.ornament_ref_note_index,
        expected_start_time=row.expected_start_time,
        segment_id=row.segment_id,
        cluster_id=row.cluster_id,
        signed_timing_error=row.signed_timing_error,
        pitch_mismatch_error=row.pitch_mismatch_error,
        duration_error=row.duration_error,
        dynamic_jerkiness=row.dynamic_jerkiness,
        tempo_evenness=row.tempo_evenness,
        tempo_ratio_delta=row.tempo_ratio_delta,
        velocity_deviation=row.velocity_deviation,
        chord_offset=row.chord_offset,
        error_cost=row.error_cost,
    )



def performance_notes_for_practice(db: Session, practice_id: str) -> list[AlignedNote]:
    rows = db.scalars(
        select(PerformanceNote)
        .join(Segment, Segment.id == PerformanceNote.segment_id)
        .where(Segment.practice_id == practice_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()
    return [performance_row_to_aligned(row) for row in rows]


def performance_notes_for_reference(db: Session, reference_id: str) -> list[AlignedNote]:
    rows = db.scalars(
        select(PerformanceNote)
        .join(Segment, Segment.id == PerformanceNote.segment_id)
        .where(Segment.reference_id == reference_id)
        .order_by(PerformanceNote.onset.asc(), PerformanceNote.pitch.asc(), PerformanceNote.id.asc())
    ).all()
    return [performance_row_to_aligned(row) for row in rows]

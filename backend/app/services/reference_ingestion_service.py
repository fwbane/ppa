"""Reference file ingestion workflows."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import tempfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ReferenceNote, ReferencePiece
from app.services.metrics import build_reference_clusters
from app.services.midi_processor import MidiProcessingError, MidiProcessor
from app.services.reference_seed_builder import ReferenceSeedBuilder
from app.services.score_import import ScoreImportError, ScoreNoteInfo, import_score, is_score_filename


@dataclass(frozen=True)
class IngestionResult:
    """Result for processing a single uploaded reference file."""

    filename: str
    status: str
    reference_id: str | None = None
    note_count: int = 0
    coarse_seed_size: int = 0
    error: str | None = None


class ReferenceIngestionService:
    """Ingest reference MIDI files or MusicXML scores and persist reusable coarse seeds."""

    def __init__(self, db: Session, seed_builder: ReferenceSeedBuilder | None = None):
        self.db = db
        self.seed_builder = seed_builder or ReferenceSeedBuilder()

    def ingest_reference_file(self, filename: str, content: bytes) -> IngestionResult:
        safe_name = Path(filename).name if filename else "reference.mid"
        if not content:
            return IngestionResult(filename=safe_name, status="failed", error="File is empty.")

        file_hash = hashlib.sha256(content).hexdigest()
        existing = self.db.scalar(select(ReferencePiece).where(ReferencePiece.file_sha256 == file_hash))
        if existing is not None:
            return IngestionResult(
                filename=safe_name,
                status="duplicate",
                reference_id=existing.id,
                note_count=len(existing.notes),
                coarse_seed_size=len(existing.coarse_seed_signature),
            )

        try:
            if is_score_filename(safe_name):
                score = import_score(content)
                notes = score.notes
                score_info: list[ScoreNoteInfo] | None = score.info
                timing_metadata: dict[str, object] = {
                    "source": "musicxml",
                    "measure_starts_ms": score.measure_starts_ms,
                    "hidden_notes_dropped": score.hidden_notes_dropped,
                    "grace_notes_dropped": score.grace_notes_dropped,
                    "warnings": score.warnings,
                }
            else:
                with tempfile.NamedTemporaryFile(suffix=".mid", delete=True) as temp_file:
                    temp_file.write(content)
                    temp_file.flush()
                    notes, metadata = MidiProcessor(temp_file.name).extract_notes_with_metadata()
                score_info = None
                timing_metadata = metadata.timing_metadata
        except MidiProcessingError as exc:
            return IngestionResult(filename=safe_name, status="failed", error=exc.message)
        except ScoreImportError as exc:
            return IngestionResult(filename=safe_name, status="failed", error=str(exc))

        if not notes:
            return IngestionResult(filename=safe_name, status="failed", error="No playable notes found.")

        seed_signature = self.seed_builder.build_seed_signature(notes)
        stem_title = Path(safe_name).stem or "Untitled Reference"
        reference = ReferencePiece(
            title=stem_title,
            composer="Unknown",
            filename=safe_name,
            file_sha256=file_hash,
            coarse_seed_signature=seed_signature,
            timing_metadata=timing_metadata,
            seed_version=1,
        )
        self.db.add(reference)
        self.db.flush()

        cluster_by_index = build_reference_clusters(notes)
        for idx, note in enumerate(notes):
            self.db.add(
                ReferenceNote(
                    reference_id=reference.id,
                    note_index=idx,
                    pitch=note.pitch,
                    onset=note.onset,
                    duration=note.duration,
                    velocity=note.velocity,
                    cluster_id=cluster_by_index.get(idx),
                    **(asdict(score_info[idx]) if score_info else {}),
                )
            )

        self.db.commit()
        self.db.refresh(reference)
        return IngestionResult(
            filename=safe_name,
            status="ingested",
            reference_id=reference.id,
            note_count=len(notes),
            coarse_seed_size=len(seed_signature),
        )

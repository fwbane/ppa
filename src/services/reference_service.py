"""Reference workflows and metadata enrichment."""

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status

from ..common import get_logger
from ..library_manager import scan_directory_for_references
from ..load_midi import load_midi_notes
from ..repositories import ReferenceRepository, SessionRepository

logger = get_logger(__name__)


class ReferenceService:
    """Service for reference CRUD and analytics views."""

    def __init__(
        self,
        reference_repo: ReferenceRepository,
        session_repo: SessionRepository,
    ) -> None:
        self.reference_repo = reference_repo
        self.session_repo = session_repo

    def list_references(self, include_stats: bool = False) -> list[dict[str, Any]]:
        references = self.reference_repo.list()
        if not include_stats:
            return references

        for ref in references:
            ref_id = ref.get("id")
            if ref_id is None:
                continue
            stats = self.reference_repo.stats(ref_id)
            if stats:
                ref["avg_accuracy"] = stats.get("avg_accuracy")
                ref["avg_notes_per_second"] = stats.get("avg_notes_per_second")
                ref["avg_normalized_dtw_cost"] = stats.get("avg_normalized_dtw_cost")
                ref["avg_timing_error"] = stats.get("avg_onset_error")
                ref["avg_togetherness_score"] = stats.get("avg_togetherness_score")
                ref["total_practice_count"] = stats.get("total_spans", 0)
            else:
                ref["avg_accuracy"] = None
                ref["avg_notes_per_second"] = None
                ref["avg_normalized_dtw_cost"] = None
                ref["avg_timing_error"] = None
                ref["avg_togetherness_score"] = None
                ref["total_practice_count"] = 0
        return references

    def get_reference(self, reference_id: int) -> dict[str, Any]:
        ref = self.reference_repo.get(reference_id)
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )

        try:
            notes = load_midi_notes(ref["filename"])
            ref["notes"] = [
                {
                    "time_start": float(n.start_time),
                    "time_end": float(n.end_time),
                    "pitch": n.pitch,
                    "status": "correct",
                    "error_category": None,
                }
                for n in notes
            ]
        except Exception as exc:
            logger.warning(
                "Could not load notes for reference %s: %s", reference_id, exc
            )
            ref["notes"] = []
        return ref

    def add_reference(
        self,
        file: UploadFile,
        title: str | None,
        composer: str | None,
        performer: str | None,
    ) -> dict[str, Any]:
        if not file.filename or not file.filename.endswith((".mid", ".midi")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File must be a MIDI file (.mid or .midi)",
            )

        suffix = Path(file.filename).suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
            shutil.copyfileobj(file.file, temp_file)
            temp_file_path = temp_file.name

        if not title:
            title = os.path.basename(file.filename)
            if title.endswith(".mid") or title.endswith(".midi"):
                title = title[:-4]

        ref_id = self.reference_repo.add(
            filepath=temp_file_path,
            title=title or "Unknown",
            composer=composer or "Unknown",
            performer=performer or "Unknown",
        )
        if not ref_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to add reference to database",
            )
        return {
            "id": ref_id,
            "title": title or "Unknown",
            "composer": composer,
            "performer": performer,
            "filename": file.filename,
            "message": "Reference added successfully",
        }

    def scan_directory(self, directory_path: str) -> dict[str, Any]:
        if not os.path.isdir(directory_path):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Directory does not exist: {directory_path}",
            )

        midi_files = scan_directory_for_references(directory_path)
        if not midi_files:
            return {
                "message": "No MIDI files found in directory",
                "added_count": 0,
                "references": [],
            }

        added_references: list[dict[str, Any]] = []
        for filepath in midi_files:
            try:
                title = os.path.basename(filepath)
                if title.endswith((".mid", ".midi")):
                    title = title[:-4]
                ref_id = self.reference_repo.add(
                    filepath=filepath,
                    title=title or "Unknown",
                    composer="Unknown",
                    performer="Unknown",
                )
                if ref_id:
                    added_references.append(
                        {"id": ref_id, "title": title, "filename": filepath}
                    )
            except Exception as exc:
                logger.warning("Failed to add reference from %s: %s", filepath, exc)
        return {
            "message": f"Successfully added {len(added_references)} references",
            "added_count": len(added_references),
            "references": added_references,
        }

    def update_reference(
        self,
        reference_id: int,
        title: str | None,
        composer: str | None,
        performer: str | None,
    ) -> dict[str, Any]:
        success = self.reference_repo.update(reference_id, title, composer, performer)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        return {
            "message": "Reference updated successfully",
            "reference_id": reference_id,
        }

    def reference_history(self, reference_id: int) -> list[dict[str, Any]]:
        ref = self.reference_repo.get(reference_id)
        if not ref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Reference {reference_id} not found",
            )
        all_sessions = self.session_repo.list()
        historical_data: list[dict[str, Any]] = []
        for session_summary in all_sessions:
            raw_id = session_summary.get("id")
            try:
                session_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            session_detail = self.session_repo.get(session_id)
            if not session_detail or not session_detail.get("spans"):
                continue
            for span_index, span in enumerate(session_detail["spans"]):
                if span.get("ref_id") != reference_id:
                    continue
                analysis_results = span.get("analysis_results", {})
                timestamp = session_detail.get("timestamp", "")
                date = timestamp.split("T")[0] if "T" in timestamp else timestamp[:10]
                historical_data.append(
                    {
                        "span_id": span.get("span_id"),
                        "span_index": span_index,
                        "date": date,
                        "alignment_score": round(
                            float(analysis_results.get("dtw_cost", 0)), 1
                        ),
                        "session_id": session_id,
                        "analysis_results": analysis_results,
                    }
                )
        historical_data.sort(key=lambda x: x["date"])
        return historical_data

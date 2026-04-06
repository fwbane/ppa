"""Notebook-oriented workflow helpers for backend testing.

This module provides a direct-Python entrypoint for common backend workflows
without requiring HTTP calls.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException

from .audacity_labels import export_spans_to_audacity_labels, parse_label_file
from .common import get_logger
from .db_manager import init_db
from .dtw import get_refined_threshold
from .load_midi import load_midi_notes
from .note import Note, serialize_notes
from .performance import Performance
from .repositories import ReferenceRepository, SessionRepository
from .services.path_service import resolve_session_file_path
from .session import Session
from .session_analysis import refine_match
from .settings import DB_PATH

logger = get_logger(__name__)

LabelAlignMode = Literal["time", "index"]


def _iter_midi_files(folder: str | os.PathLike[str], recursive: bool) -> list[Path]:
    base = Path(folder)
    if not base.exists() or not base.is_dir():
        raise ValueError(f"Directory does not exist: {base}")
    pattern = "**/*" if recursive else "*"
    files = [
        p
        for p in sorted(base.glob(pattern))
        if p.is_file() and p.suffix.lower() in {".mid", ".midi"}
    ]
    return files


def _note_from_dict(note_data: dict[str, Any]) -> Note:
    start_time = float(note_data.get("start_time", 0.0))
    end_time = float(note_data.get("end_time", start_time))
    return Note(
        pitch=int(note_data.get("pitch", 0)),
        start_time=start_time,
        end_time=end_time,
        velocity=int(note_data.get("velocity", 0)),
        duration=float(note_data.get("duration", end_time - start_time)),
        cluster_id=int(note_data.get("cluster_id", -1)),
        previous_time_offset=float(note_data.get("previous_time_offset", 0.0)),
        next_time_offset=float(note_data.get("next_time_offset", 0.0)),
    )


def _safe_resolve_session_file_path(session_filename: str) -> str:
    try:
        return resolve_session_file_path(session_filename)
    except HTTPException as exc:
        raise FileNotFoundError(exc.detail) from exc


def _build_span_analysis(result: object, performance: Performance) -> dict[str, Any]:  # noqa: ANN401
    return {
        "dtw_cost": result.cost,
        "avg_tempo_ratio": 1.0,
        "matched_count": result.matched_count,
        "missed_count": result.missed_count,
        "additional_count": result.additional_count,
        "num_notes": result.num_notes,
        "normalized_dtw_cost": result.normalized_dtw_cost,
        "num_right_notes": result.num_right_notes,
        "percent_right_notes": result.percent_right_notes,
        "num_wrong_notes": result.num_wrong_notes,
        "num_extra_notes": result.num_extra_notes,
        "num_missed_notes": result.num_missed_notes,
        "notes_per_second": result.notes_per_second,
        "avg_absolute_duration_error": result.avg_absolute_duration_error,
        "avg_absolute_tempo_evenness": result.avg_absolute_tempo_evenness,
        "avg_absolute_dynamic_jerkiness": result.avg_absolute_dynamic_jerkiness,
        "togetherness_score": result.togetherness_score,
        "average_onset_error": result.average_onset_error,
        "timing_stats": result.detailed_stats.get("timing_stats", {}),
        "dynamics_stats": result.detailed_stats.get("dynamics_stats", {}),
        "evenness_stats": result.detailed_stats.get("evenness_stats", {}),
        "velocity_stats": result.detailed_stats.get("velocity_stats", {}),
        "duration_stats": result.detailed_stats.get("duration_stats", {}),
        "notes": serialize_notes(performance.performance_notes),
        "reference_notes": serialize_notes(performance.reference_notes),
    }


def _find_start_index(notes: list[Note], start_time: float) -> int:
    for idx, note in enumerate(notes):
        if note.end_time >= start_time:
            return idx
    return len(notes) - 1


def _find_end_index(notes: list[Note], end_time: float) -> int:
    for idx in range(len(notes) - 1, -1, -1):
        if notes[idx].start_time <= end_time:
            return idx
    return 0


def create_clean_test_db(
    db_path: str = DB_PATH,
    references_dir: str | None = None,
    recursive: bool = True,
) -> dict[str, Any]:
    """Create a clean test database and optionally seed references."""
    db_file = Path(db_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    if db_file.exists():
        db_file.unlink()
    init_db(str(db_file))

    result: dict[str, Any] = {
        "db_path": str(db_file),
        "db_created": True,
        "references_added": 0,
    }
    if references_dir:
        seeded = load_reference_folder(
            references_dir=references_dir,
            db_path=str(db_file),
            recursive=recursive,
        )
        result["references_added"] = seeded["added_count"]
        result["references"] = seeded["references"]
    return result


def load_reference_folder(
    references_dir: str,
    db_path: str = DB_PATH,
    recursive: bool = True,
) -> dict[str, Any]:
    """Load all MIDI references in a folder into the database."""
    reference_repo = ReferenceRepository(db_path)
    midi_files = _iter_midi_files(references_dir, recursive=recursive)
    added: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    existing_by_filename = {
        str(ref.get("filename")): ref.get("id")
        for ref in reference_repo.list()
        if ref.get("filename")
    }

    for file_path in midi_files:
        abs_path = str(file_path.resolve())
        if abs_path in existing_by_filename:
            skipped.append({"id": existing_by_filename[abs_path], "filename": abs_path})
            continue

        stem = file_path.stem
        ref_id = reference_repo.add(
            filepath=abs_path,
            title=stem or "Unknown",
            composer="Unknown",
            performer="Unknown",
        )
        if ref_id:
            added.append({"id": ref_id, "title": stem, "filename": abs_path})

    return {
        "added_count": len(added),
        "skipped_count": len(skipped),
        "references": added,
        "skipped": skipped,
    }


def load_performance_folder_to_sessions(
    performances_dir: str,
    db_path: str = DB_PATH,
    reference_library: list[dict[str, Any]] | None = None,
    recursive: bool = True,
    skip_existing: bool = True,
) -> dict[str, Any]:
    """Analyze all performance MIDIs in a folder and store sessions."""
    session_repo = SessionRepository(db_path)
    reference_repo = ReferenceRepository(db_path)
    midi_files = _iter_midi_files(performances_dir, recursive=recursive)
    references = (
        reference_library if reference_library is not None else reference_repo.list()
    )
    if not references:
        raise ValueError("No references found in database. Load references first.")

    results: list[dict[str, Any]] = []
    for file_path in midi_files:
        perf_path = str(file_path.resolve())
        existing = session_repo.get_by_filename(perf_path)
        if existing and skip_existing:
            results.append(
                {
                    "filename": perf_path,
                    "session_id": existing["id"],
                    "status": "skipped_existing",
                }
            )
            continue

        existing_session_id = existing["id"] if existing else None
        session = Session(
            performance_file_path=perf_path,
            session_id=existing_session_id if not skip_existing else None,
            skip_auto_save=True,
        )
        if not session.performance_notes:
            results.append({"filename": perf_path, "status": "failed_no_notes"})
            continue

        session.scan_and_identify(references)
        session.create_performances(references)
        session.process_all_results()
        session_id = session.save_to_db(db_path, original_filename=perf_path)
        results.append(
            {
                "filename": perf_path,
                "session_id": session_id,
                "status": "updated" if existing_session_id else "created",
                "spans_count": len(session.detected_spans),
            }
        )

    return {
        "processed_count": len(results),
        "results": results,
    }


def resolve_reference_notes(reference_id: int, db_path: str = DB_PATH) -> list[Note]:
    """Return reference notes from DB cache first, MIDI fallback second."""
    reference_repo = ReferenceRepository(db_path)
    cached_notes = reference_repo.notes(reference_id)
    if cached_notes:
        return [_note_from_dict(note_data) for note_data in cached_notes]

    reference = reference_repo.get(reference_id)
    if not reference:
        raise ValueError(f"Reference {reference_id} not found")
    filename = str(reference.get("filename", ""))
    if not filename:
        raise ValueError(f"Reference {reference_id} does not have a filename")
    return load_midi_notes(filename)


def resolve_session_notes(session_id: int, db_path: str = DB_PATH) -> list[Note]:
    """Return session notes from DB cache first, MIDI fallback second."""
    session_repo = SessionRepository(db_path)
    cached_notes = session_repo.notes(session_id)
    if cached_notes:
        return [_note_from_dict(note_data) for note_data in cached_notes]

    session_data = session_repo.get(session_id)
    if not session_data:
        raise ValueError(f"Session {session_id} not found")
    session_filename = str(session_data.get("filename", ""))
    session_path = _safe_resolve_session_file_path(session_filename)
    return load_midi_notes(session_path)


def _align_span(
    session_id: int,
    ref_id: int,
    start_idx: int,
    end_idx: int,
    db_path: str,
    threshold: float | None,
    persist: bool,
) -> dict[str, Any]:
    session_repo = SessionRepository(db_path)
    reference_repo = ReferenceRepository(db_path)
    session_data = session_repo.get(session_id)
    if not session_data:
        raise ValueError(f"Session {session_id} not found")

    reference_data = reference_repo.get(ref_id)
    if not reference_data:
        raise ValueError(f"Reference {ref_id} not found")

    session_path = _safe_resolve_session_file_path(
        str(session_data.get("filename", ""))
    )
    session = Session(
        performance_file_path=session_path,
        session_id=session_id,
        skip_auto_save=True,
    )
    if not session.performance_notes:
        raise ValueError("No session notes available for alignment")

    if start_idx < 0 or end_idx < 0 or start_idx >= end_idx:
        raise ValueError(f"Invalid note index range: ({start_idx}, {end_idx})")
    if end_idx >= len(session.performance_notes):
        raise ValueError(
            f"End note index {end_idx} out of bounds for {len(session.performance_notes)} notes"
        )

    reference_notes = resolve_reference_notes(ref_id, db_path=db_path)
    threshold_value = threshold
    if threshold_value is None:
        threshold_value = get_refined_threshold(str(reference_data["filename"]))

    result = refine_match(
        reference_notes=reference_notes,
        performance_notes=session.performance_notes,
        start_idx=start_idx,
        end_idx=end_idx,
        ref_id=ref_id,
        threshold_value=threshold_value,
    )
    if not result.is_valid:
        raise ValueError("Alignment failed for requested span")

    performance = Performance(
        ref_id=ref_id,
        session_id=session_id,
        perf_notes=session.performance_notes[result.perf_start : result.perf_end + 1],
        reference_notes=reference_notes,
        alignment_result=result,
    )
    performance.process_dtw_results()
    analysis_results = _build_span_analysis(result, performance)
    new_span = {
        "span_id": result.span_id or str(uuid.uuid4()),
        "ref_id": ref_id,
        "ref_title": reference_data.get("title", f"Reference {ref_id}"),
        "start_note_index": result.perf_start,
        "end_note_index": result.perf_end,
        "start_time": result.start_time,
        "end_time": result.end_time,
        "analysis_results": analysis_results,
    }

    if persist:
        spans = list(session_data.get("spans", []))
        spans.append(new_span)
        success = session_repo.update_spans(session_id, spans)
        if not success:
            raise RuntimeError("Failed to persist aligned span")

    return {"session_id": session_id, "persisted": persist, "span": new_span}


def align_span_by_time(
    session_id: int,
    ref_id: int,
    start_time: float,
    end_time: float,
    db_path: str = DB_PATH,
    threshold: float | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Align a span using start/end times in seconds."""
    session_notes = resolve_session_notes(session_id, db_path=db_path)
    if not session_notes:
        raise ValueError(f"Session {session_id} has no notes")

    start_idx = _find_start_index(session_notes, start_time)
    end_idx = _find_end_index(session_notes, end_time)
    return _align_span(
        session_id=session_id,
        ref_id=ref_id,
        start_idx=start_idx,
        end_idx=end_idx,
        db_path=db_path,
        threshold=threshold,
        persist=persist,
    )


def align_span_by_note_index(
    session_id: int,
    ref_id: int,
    start_idx: int,
    end_idx: int,
    db_path: str = DB_PATH,
    threshold: float | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Align a span using explicit note indices."""
    return _align_span(
        session_id=session_id,
        ref_id=ref_id,
        start_idx=start_idx,
        end_idx=end_idx,
        db_path=db_path,
        threshold=threshold,
        persist=persist,
    )


def align_from_audacity_labels(
    session_id: int,
    ref_id: int,
    labels_path: str,
    mode: LabelAlignMode = "time",
    db_path: str = DB_PATH,
    threshold: float | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Run span alignment for each Audacity label in a label file."""
    labels = parse_label_file(labels_path)
    aligned_spans: list[dict[str, Any]] = []
    for idx, label in enumerate(labels):
        if mode == "time":
            payload = align_span_by_time(
                session_id=session_id,
                ref_id=ref_id,
                start_time=label.start_time,
                end_time=label.end_time,
                db_path=db_path,
                threshold=threshold,
                persist=persist,
            )
        else:
            start_idx = int(round(label.start_time))
            end_idx = int(round(label.end_time))
            payload = align_span_by_note_index(
                session_id=session_id,
                ref_id=ref_id,
                start_idx=start_idx,
                end_idx=end_idx,
                db_path=db_path,
                threshold=threshold,
                persist=persist,
            )
        span = payload["span"]
        if label.text:
            span["label_text"] = label.text
        span["label_index"] = idx
        aligned_spans.append(span)

    return {"labels_processed": len(labels), "aligned_spans": aligned_spans}


def export_session_spans_as_labels(
    session_id: int,
    output_path: str,
    db_path: str = DB_PATH,
    include_ref_title: bool = True,
) -> dict[str, Any]:
    """Export persisted session spans into an Audacity label text file."""
    session_repo = SessionRepository(db_path)
    session_data = session_repo.get(session_id)
    if not session_data:
        raise ValueError(f"Session {session_id} not found")
    spans = session_data.get("spans", [])

    text_template = "{index}"
    if include_ref_title:
        text_template = "{index} {ref_title}"
    export_path = export_spans_to_audacity_labels(
        spans=spans,
        path=output_path,
        text_template=text_template,
    )
    logger.info(
        "Exported %s spans for session %s to %s",
        len(spans),
        session_id,
        export_path,
    )
    return {
        "session_id": session_id,
        "spans_exported": len(spans),
        "output_path": str(export_path),
    }

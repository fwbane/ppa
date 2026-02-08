"""
Backend profiling test for the upload-and-analyze flow.

Steps covered:
1) Initialize a fresh DB
2) Add all references from data/reference
3) Upload and analyze data/performance/20260131_practice.mid via API flow
4) Write spans and details to a timestamped file
5) Print profiler output and write it to a log file
6) Remove the test database
"""

from __future__ import annotations

import cProfile
import io
import json
import os
import pstats
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List

from fastapi.testclient import TestClient

from src import api
from dataclasses import asdict

from src.alignmentResult import AlignmentResult
from src.db_manager import (
    add_reference_midi,
    convert_numpy_types,
    get_all_references,
    get_session_by_id,
    init_db,
)
from src.library_manager import scan_directory_for_references


REFERENCE_DIR = Path("data/reference")
PERFORMANCE_FILE = Path("data/performance/20260131_practice.mid")
PROFILE_DB_PATH = Path("data/reference_library_profile_test.db")
OUTPUT_DIR = Path("logs/profile_runs")


def _init_clean_db(db_path: Path) -> None:
    if db_path.exists():
        db_path.unlink()
    init_db(str(db_path))


def _add_references(ref_dir: Path, db_path: Path) -> List[Dict[str, Any]]:
    if not ref_dir.exists():
        raise FileNotFoundError(f"Reference directory not found: {ref_dir}")

    reference_files = scan_directory_for_references(str(ref_dir))
    if not reference_files:
        raise RuntimeError(f"No reference MIDI files found in {ref_dir}")

    for filepath in reference_files:
        add_reference_midi(
            filepath=filepath,
            title=os.path.basename(filepath),
            composer="Unknown",
            performer="Unknown",
            db_path=str(db_path),
        )

    return get_all_references(str(db_path))


def _profile_upload_and_analyze(performance_file: Path, db_path: Path) -> Dict[str, Any]:
    if not performance_file.exists():
        raise FileNotFoundError(f"Performance file not found: {performance_file}")

    api.DB_PATH = str(db_path)

    profiler = cProfile.Profile()
    start_time = time.perf_counter()

    with TestClient(api.app) as client:
        with performance_file.open("rb") as handle:
            profiler.enable()
            response = client.post(
                "/api/v1/sessions",
                files={"file": (performance_file.name, handle, "audio/midi")},
            )
            profiler.disable()

    elapsed = time.perf_counter() - start_time
    response.raise_for_status()

    payload = response.json()
    payload["elapsed_seconds"] = elapsed
    return {
        "payload": payload,
        "profiler": profiler,
    }


def _write_spans_snapshot(timestamp: str, db_path: Path, session_id: int) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / f"{timestamp}.json"

    session_data = get_session_by_id(session_id, str(db_path))
    if not session_data:
        raise RuntimeError(f"Failed to fetch session {session_id} from DB")

    snapshot = {
        "session": {
            "id": session_data.get("id"),
            "timestamp": session_data.get("timestamp"),
            "filename": session_data.get("filename"),
            "duration": session_data.get("duration"),
            "spans_count": len(session_data.get("spans", [])),
        },
        "spans": session_data.get("spans", []),
    }

    output_path.write_text(json.dumps(_json_safe(snapshot), indent=2))
    return output_path


def _json_safe(value: Any) -> Any:
    if isinstance(value, AlignmentResult):
        return convert_numpy_types(asdict(value))
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return convert_numpy_types(value)


def _write_profiler_output(timestamp: str, profiler: cProfile.Profile) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    log_path = OUTPUT_DIR / f"{timestamp}_profile.txt"

    stats_stream = io.StringIO()
    stats = pstats.Stats(profiler, stream=stats_stream).sort_stats(
        pstats.SortKey.CUMULATIVE
    )
    stats.print_stats(80)
    profile_text = stats_stream.getvalue()

    print(profile_text)
    log_path.write_text(profile_text)
    return log_path


def _cleanup_db(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()


def run_backend_profile() -> None:
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")

    try:
        _init_clean_db(PROFILE_DB_PATH)

        references = _add_references(REFERENCE_DIR, PROFILE_DB_PATH)
        print(f"Loaded {len(references)} references from {REFERENCE_DIR}")

        results = _profile_upload_and_analyze(PERFORMANCE_FILE, PROFILE_DB_PATH)
        payload = results["payload"]
        profiler = results["profiler"]

        session_id = payload.get("session_id") or payload.get("id")
        if not session_id:
            raise RuntimeError(f"Missing session ID in response: {payload}")

        spans_path = _write_spans_snapshot(timestamp, PROFILE_DB_PATH, session_id)
        profile_log_path = _write_profiler_output(timestamp, profiler)

        print(
            "\n".join(
                [
                    "Profile run completed.",
                    f"Session ID: {session_id}",
                    f"Elapsed seconds: {payload.get('elapsed_seconds'):.2f}",
                    f"Spans snapshot: {spans_path}",
                    f"Profiler log: {profile_log_path}",
                ]
            )
        )
    finally:
        _cleanup_db(PROFILE_DB_PATH)


if __name__ == "__main__":
    run_backend_profile()


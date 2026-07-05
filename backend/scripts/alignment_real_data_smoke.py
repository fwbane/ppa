#!/usr/bin/env python3
"""Upload real MIDI references + practice file and validate alignment endpoints."""

from __future__ import annotations

import argparse
import contextlib
from pathlib import Path
import sys
from typing import Any

try:
    import httpx
except ModuleNotFoundError as exc:  # pragma: no cover - runtime guard for local usage
    raise SystemExit("Missing dependency: install httpx (pip install httpx)") from exc


REQUIRED_ANALYTICS_FIELDS = (
    "cluster_id",
    "signed_timing_error",
    "pitch_mismatch_error",
    "duration_error",
    "dynamic_jerkiness",
    "tempo_evenness",
    "error_cost",
    "ref_note_index",
    "expected_start_time",
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-test PPA2 backend with a real reference folder and practice MIDI."
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Backend base URL (without /api), default: http://127.0.0.1:8000",
    )
    parser.add_argument(
        "--references-dir",
        required=True,
        help="Folder containing .mid/.midi files to upload as references.",
    )
    parser.add_argument(
        "--practice-file",
        required=True,
        help="Path to one .mid/.midi file to upload as test practice.",
    )
    parser.add_argument(
        "--trend-mode",
        default="error_cost",
        help="Reference detail trend mode (timing, pitch, duration, jerkiness, tempo_evenness, error_cost).",
    )
    return parser.parse_args()


def _discover_midi_files(folder: Path) -> list[Path]:
    return sorted([*folder.rglob("*.mid"), *folder.rglob("*.midi")])


def _api_url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}/api{path}"


def _send_json(
    client: httpx.Client,
    *,
    method: str,
    url: str,
    context: str,
    **kwargs: Any,
) -> dict[str, Any]:
    try:
        response = client.request(method, url, **kwargs)
    except httpx.ConnectError as exc:
        raise RuntimeError(
            "Cannot connect to backend API. Start the server first, for example:\n"
            "  uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
        ) from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"Timed out while waiting for backend during: {context}") from exc
    except httpx.RequestError as exc:
        raise RuntimeError(f"HTTP request failed during {context}: {exc}") from exc

    return _check_response(response, context)


def _ensure_backend_reachable(client: httpx.Client, base_url: str) -> None:
    health_url = f"{base_url.rstrip('/')}/health"
    _send_json(
        client,
        method="GET",
        url=health_url,
        context="health check",
        timeout=10.0,
    )


def _check_response(resp: httpx.Response, context: str) -> dict[str, Any]:
    if 200 <= resp.status_code < 300:
        return resp.json()
    print(f"[ERROR] {context} failed with status={resp.status_code}")
    with contextlib.suppress(Exception):
        print(resp.json())
    resp.raise_for_status()
    raise AssertionError("Unreachable")


def _upload_reference_folder(client: httpx.Client, base_url: str, midi_paths: list[Path]) -> list[str]:
    opened_files = []
    files = []
    try:
        for path in midi_paths:
            handle = path.open("rb")
            opened_files.append(handle)
            files.append(("files", (path.name, handle, "audio/midi")))
        payload = _send_json(
            client,
            method="POST",
            url=_api_url(base_url, "/references/upload-batch"),
            context="reference batch upload",
            files=files,
            timeout=120.0,
        )
    finally:
        for handle in opened_files:
            handle.close()

    ingested_or_duplicate = [
        item["reference_id"]
        for item in payload["results"]
        if item["status"] in {"ingested", "duplicate"} and item.get("reference_id")
    ]
    if not ingested_or_duplicate:
        raise RuntimeError("No references were ingested. Check MIDI validity and backend logs.")
    print(
        "[OK] Uploaded references:",
        f"total={payload['total_files']} ingested={payload['ingested_count']}",
        f"duplicate={payload['duplicate_count']} failed={payload['failed_count']}",
    )
    return ingested_or_duplicate


def main() -> int:
    args = _parse_args()
    references_dir = Path(args.references_dir).expanduser().resolve()
    practice_file = Path(args.practice_file).expanduser().resolve()

    if not references_dir.exists() or not references_dir.is_dir():
        raise FileNotFoundError(f"References directory not found: {references_dir}")
    if not practice_file.exists() or not practice_file.is_file():
        raise FileNotFoundError(f"Practice MIDI file not found: {practice_file}")

    midi_paths = _discover_midi_files(references_dir)
    if not midi_paths:
        raise RuntimeError(f"No .mid/.midi files found in: {references_dir}")

    with httpx.Client() as client:
        _ensure_backend_reachable(client, args.base_url)
        reference_ids = _upload_reference_folder(client, args.base_url, midi_paths)

        with practice_file.open("rb") as handle:
            upload_payload = _send_json(
                client,
                method="POST",
                url=_api_url(args.base_url, "/practices/upload"),
                context="practice upload",
                files={"file": (practice_file.name, handle, "audio/midi")},
                timeout=120.0,
            )
        practice_id = upload_payload["practice_id"]
        print(f"[OK] Uploaded practice: practice_id={practice_id}")

        practice_detail = _send_json(
            client,
            method="GET",
            url=_api_url(args.base_url, f"/practices/{practice_id}"),
            context="practice detail",
        )
        segments = practice_detail["segments"]
        if not segments:
            # If coarse segmentation misses, force one manual segment against first reference.
            notes = practice_detail["notes"]
            if not notes:
                raise RuntimeError("Practice has no notes after upload; cannot validate alignment.")
            end_time = max(note["onset"] + note["duration"] for note in notes)
            segment_payload = {
                "reference_id": reference_ids[0],
                "start_time": 0.0,
                "end_time": float(end_time),
            }
            segment_response = _send_json(
                client,
                method="POST",
                url=_api_url(args.base_url, f"/practices/{practice_id}/segments"),
                context="manual segment creation",
                json=segment_payload,
            )
            segments = segment_response["segments"]
            print(f"[OK] Added manual segment for reference_id={reference_ids[0]}")

        first_segment = segments[0]
        reference_id = first_segment["reference_id"]
        segment_id = first_segment["segment_id"]
        segment_start = float(first_segment["start_time"])
        segment_end = float(first_segment["end_time"])

        performance_payload = _send_json(
            client,
            method="GET",
            url=_api_url(args.base_url, f"/practices/{practice_id}/performances/{reference_id}"),
            context="performance detail",
        )
        if not performance_payload["performance_notes"]:
            raise RuntimeError("No aligned performance notes returned.")
        first_note = performance_payload["performance_notes"][0]
        missing_fields = [field for field in REQUIRED_ANALYTICS_FIELDS if field not in first_note]
        if missing_fields:
            raise RuntimeError(f"Missing analytics fields in aligned note: {missing_fields}")
        print(f"[OK] Performance detail returned aligned notes={len(performance_payload['performance_notes'])}")

        window_start = max(0.0, segment_start)
        window_end = max(window_start + 1.0, segment_end)
        window_payload = _send_json(
            client,
            method="GET",
            url=_api_url(
                args.base_url,
                f"/practices/{practice_id}/segments/{segment_id}/notes?start_time={window_start}&end_time={window_end}",
            ),
            context="segment notes window",
        )
        if not window_payload["items"]:
            raise RuntimeError("Time-window notes endpoint returned no items.")

        refs_payload = _send_json(
            client,
            method="GET",
            url=_api_url(args.base_url, "/references?limit=25&offset=0"),
            context="reference list",
        )
        if not refs_payload["items"]:
            raise RuntimeError("Reference list is empty after uploads.")

        detail_payload = _send_json(
            client,
            method="GET",
            url=_api_url(args.base_url, f"/references/{reference_id}?trend_mode={args.trend_mode}"),
            context="reference detail",
        )
        if "historical_note_averages" not in detail_payload or "trend_timeline" not in detail_payload:
            raise RuntimeError("Reference detail payload missing expected analytics sections.")

    print("[SUCCESS] Alignment smoke test completed successfully.")
    print(
        f"practice_id={practice_id} reference_id={reference_id} segment_id={segment_id} "
        f"window_notes={len(window_payload['items'])}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[ERROR] {exc}")
        sys.exit(1)

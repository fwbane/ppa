from __future__ import annotations

import tempfile

import mido
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_db
from app.db.models import Base
from app.main import create_app


def _build_midi_bytes(pitches: list[int]) -> bytes:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    for pitch in pitches:
        track.append(mido.Message("note_on", note=pitch, velocity=90, time=0))
        track.append(mido.Message("note_off", note=pitch, velocity=0, time=480))

    with tempfile.NamedTemporaryFile(suffix=".mid", delete=True) as f:
        midi.save(f.name)
        f.seek(0)
        return f.read()


def _build_client_with_test_db():
    engine = create_engine(
        "sqlite://",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(engine)

    app = create_app()

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app), app, engine


def test_reference_upload_single_file_success():
    client, app, engine = _build_client_with_test_db()
    try:
        midi_bytes = _build_midi_bytes([60, 62, 64])
        response = client.post(
            "/api/references/upload",
            files={"file": ("reference_a.mid", midi_bytes, "audio/midi")},
        )
        assert response.status_code == 201
        payload = response.json()
        assert payload["result"]["status"] == "ingested"
        assert payload["result"]["note_count"] == 3
        assert payload["result"]["coarse_seed_size"] == 3
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_reference_upload_batch_mixed_valid_invalid_and_duplicate():
    client, app, engine = _build_client_with_test_db()
    try:
        valid_midi = _build_midi_bytes([60, 62, 64, 65])
        invalid_midi = b"not-a-midi"
        response = client.post(
            "/api/references/upload-batch",
            files=[
                ("files", ("valid_1.mid", valid_midi, "audio/midi")),
                ("files", ("invalid.mid", invalid_midi, "application/octet-stream")),
                ("files", ("valid_dup.mid", valid_midi, "audio/midi")),
            ],
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["total_files"] == 3
        assert payload["ingested_count"] == 1
        assert payload["failed_count"] == 1
        assert payload["duplicate_count"] == 1
        statuses = [item["status"] for item in payload["results"]]
        assert statuses == ["ingested", "failed", "duplicate"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_reference_list_and_detail_endpoints_include_analytics():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_midi = _build_midi_bytes([60, 62, 64, 65, 67])
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        assert ref_response.status_code == 201
        reference_id = ref_response.json()["result"]["reference_id"]

        practice_midi = _build_midi_bytes([60, 63, 64, 65, 67])
        practice_response = client.post(
            "/api/practices/upload",
            files={"file": ("practice.mid", practice_midi, "audio/midi")},
        )
        assert practice_response.status_code == 202
        practice_id = practice_response.json()["practice_id"]

        segment_response = client.post(
            f"/api/practices/{practice_id}/segments",
            json={"reference_id": reference_id, "start_time": 0.0, "end_time": 2200.0},
        )
        assert segment_response.status_code == 200

        list_response = client.get("/api/references?limit=10&offset=0")
        assert list_response.status_code == 200
        list_payload = list_response.json()
        assert list_payload["total"] == 1
        assert list_payload["items"][0]["reference_id"] == reference_id
        assert list_payload["items"][0]["times_performed"] >= 1
        assert list_payload["items"][0]["filename"] == "reference.mid"
        # PRD Reference Library columns.
        library_row = list_payload["items"][0]
        for field in (
            "title",
            "composer",
            "accuracy_percent",
            "notes_per_second",
            "alignment_cost",
            "avg_timing_error_ms",
            "avg_togetherness",
            "times_performed",
            "filename",
        ):
            assert field in library_row

        detail_response = client.get(f"/api/references/{reference_id}?trend_mode=timing")
        assert detail_response.status_code == 200
        detail_payload = detail_response.json()
        assert detail_payload["reference_id"] == reference_id
        assert detail_payload["title"] == "reference"
        assert len(detail_payload["notes"]) == 5
        assert len(detail_payload["historical_note_averages"]) >= 1
        assert len(detail_payload["trend_timeline"]) >= 1
        assert len(detail_payload["performance_history"]) >= 1
        assert detail_payload["performance_history"][0]["practice_id"] == practice_id
        assert detail_payload["performance_history"][0]["alignment_cost"] is not None
        trouble_spot = detail_payload["historical_note_averages"][0]
        assert "mean_error" in trouble_spot
        assert "stddev_error" in trouble_spot
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_reference_detail_rejects_invalid_trend_mode():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_midi = _build_midi_bytes([60, 62, 64])
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        assert ref_response.status_code == 201
        reference_id = ref_response.json()["result"]["reference_id"]

        response = client.get(f"/api/references/{reference_id}?trend_mode=not-supported")
        assert response.status_code == 400
        payload = response.json()
        assert payload["error"] == "invalid_trend_mode"
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()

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


def test_practice_upload_list_and_detail_flow():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_midi = _build_midi_bytes([60, 62, 64, 65, 67, 69])
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        assert ref_response.status_code == 201

        practice_midi = _build_midi_bytes([60, 62, 64, 65, 67, 69])
        upload_response = client.post(
            "/api/practices/upload",
            files={"file": ("practice.mid", practice_midi, "audio/midi")},
        )
        assert upload_response.status_code == 202
        payload = upload_response.json()
        practice_id = payload["practice_id"]
        assert payload["status"] == "processing"

        list_response = client.get("/api/practices?limit=10&offset=0")
        assert list_response.status_code == 200
        list_payload = list_response.json()
        assert list_payload["total"] == 1
        assert list_payload["items"][0]["practice_id"] == practice_id
        assert list_payload["items"][0]["detected_references_count"] >= 0

        detail_response = client.get(f"/api/practices/{practice_id}")
        assert detail_response.status_code == 200
        detail_payload = detail_response.json()
        assert detail_payload["practice_id"] == practice_id
        assert detail_payload["filename"] == "practice.mid"
        assert len(detail_payload["notes"]) == 6
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_practice_manual_segment_performance_and_notes_window():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_midi = _build_midi_bytes([60, 62, 64, 65])
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        assert ref_response.status_code == 201
        reference_id = ref_response.json()["result"]["reference_id"]

        practice_midi = _build_midi_bytes([60, 63, 64, 65])
        upload_response = client.post(
            "/api/practices/upload",
            files={"file": ("practice.mid", practice_midi, "audio/midi")},
        )
        assert upload_response.status_code == 202
        practice_id = upload_response.json()["practice_id"]

        add_segment_response = client.post(
            f"/api/practices/{practice_id}/segments",
            json={
                "reference_id": reference_id,
                "start_time": 0.0,
                "end_time": 1800.0,
            },
        )
        assert add_segment_response.status_code == 200
        segments = add_segment_response.json()["segments"]
        assert len(segments) >= 1
        segment_id = segments[0]["segment_id"]
        assert segments[0]["reference_id"] == reference_id

        performance_response = client.get(f"/api/practices/{practice_id}/performances/{reference_id}")
        assert performance_response.status_code == 200
        performance_payload = performance_response.json()
        assert performance_payload["practice_id"] == practice_id
        assert performance_payload["reference_id"] == reference_id
        assert len(performance_payload["reference_notes"]) >= 4
        assert len(performance_payload["performance_notes"]) >= 1
        assert "accuracy_percent" in performance_payload["aggregate_stats"]
        first_aligned = performance_payload["performance_notes"][0]
        # PRD-required note-level analytical payload fields.
        for field in (
            "cluster_id",
            "signed_timing_error",
            "pitch_mismatch_error",
            "duration_error",
            "dynamic_jerkiness",
            "tempo_evenness",
            "error_cost",
            "ref_note_index",
            "expected_start_time",
        ):
            assert field in first_aligned

        window_response = client.get(
            f"/api/practices/{practice_id}/segments/{segment_id}/notes?start_time=0&end_time=700"
        )
        assert window_response.status_code == 200
        window_payload = window_response.json()
        assert window_payload["segment_id"] == segment_id
        assert window_payload["start_time"] == 0.0
        assert window_payload["end_time"] == 700.0
        assert len(window_payload["items"]) >= 1
        first_window_note = window_payload["items"][0]
        assert "velocity" in first_window_note
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_practice_upload_persists_repeated_reference_segments():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_midi = _build_midi_bytes([60, 62, 64, 65, 67, 69])
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        assert ref_response.status_code == 201
        reference_id = ref_response.json()["result"]["reference_id"]

        # Two occurrences of the same reference phrase in one practice session.
        practice_midi = _build_midi_bytes([40, 43, 60, 62, 64, 65, 67, 69, 45, 48, 60, 62, 64, 65, 67, 69])
        upload_response = client.post(
            "/api/practices/upload",
            files={"file": ("repeat-practice.mid", practice_midi, "audio/midi")},
        )
        assert upload_response.status_code == 202
        practice_id = upload_response.json()["practice_id"]

        detail_response = client.get(f"/api/practices/{practice_id}")
        assert detail_response.status_code == 200
        detail_payload = detail_response.json()
        repeated_segments = [
            segment
            for segment in detail_payload["segments"]
            if segment["reference_id"] == reference_id
        ]
        assert len(repeated_segments) >= 2

        performance_response = client.get(f"/api/practices/{practice_id}/performances/{reference_id}")
        assert performance_response.status_code == 200
        performance_payload = performance_response.json()
        assert len(performance_payload["performance_notes"]) >= 4
        assert "average_error_cost" in performance_payload["aggregate_stats"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


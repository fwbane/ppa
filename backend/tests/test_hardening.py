from __future__ import annotations

from time import perf_counter
import tempfile

import mido
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_background_session_factory, get_db
from app.db.models import Base
from app.main import create_app


def _build_midi_bytes(pitches: list[int]) -> bytes:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    for pitch in pitches:
        track.append(mido.Message("note_on", note=pitch, velocity=90, time=0))
        track.append(mido.Message("note_off", note=pitch, velocity=0, time=120))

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
    testing_session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(engine)

    app = create_app()

    def _override_get_db():
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    # Background analysis (BackgroundTasks) must use the same in-memory engine.
    app.dependency_overrides[get_background_session_factory] = lambda: testing_session_local
    return TestClient(app), app, engine


def test_error_mapping_for_validation_not_found_and_processing_failures():
    client, app, engine = _build_client_with_test_db()
    try:
        validation_response = client.get("/api/practices?limit=0&offset=0")
        assert validation_response.status_code == 422
        validation_payload = validation_response.json()
        assert validation_payload["error"] == "request_validation_error"
        assert validation_payload["details"]

        not_found_response = client.get("/api/references/does-not-exist")
        assert not_found_response.status_code == 404
        not_found_payload = not_found_response.json()
        assert not_found_payload["error"] == "reference_not_found"

        processing_response = client.post(
            "/api/references/upload",
            files={"file": ("bad.mid", b"not-a-midi", "application/octet-stream")},
        )
        assert processing_response.status_code == 422
        processing_payload = processing_response.json()
        assert processing_payload["error"] == "invalid_reference_file"
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_model_validator_value_error_serializes_to_422_not_500():
    """A model_validator raising ValueError (e.g. a bad time range) must map to
    a JSON-serializable 422, not crash the error handler on the raw exception
    object pydantic embeds in errors()[i]['ctx']."""
    client, app, engine = _build_client_with_test_db()
    try:
        response = client.put("/api/references/some-id", json={})
        assert response.status_code == 422
        payload = response.json()
        assert payload["error"] == "request_validation_error"
        assert payload["details"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_request_logging_records_upload_pipeline(caplog):
    client, app, engine = _build_client_with_test_db()
    try:
        caplog.set_level("INFO")
        midi_bytes = _build_midi_bytes([60, 62, 64])
        response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", midi_bytes, "audio/midi")},
            headers={"x-request-id": "req-hardening-test"},
        )
        assert response.status_code == 201

        log_text = caplog.text
        assert "reference_upload_started" in log_text
        assert "reference_upload_completed" in log_text
        assert "request_completed method=POST path=/api/references/upload" in log_text
        assert "req-hardening-test" in log_text
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_upload_and_notes_window_endpoint_load_smoke():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_pitches = [60 + (idx % 12) for idx in range(240)]
        reference_midi = _build_midi_bytes(reference_pitches)
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        assert ref_response.status_code == 201
        reference_id = ref_response.json()["result"]["reference_id"]

        practice_midi = _build_midi_bytes(reference_pitches)
        upload_start = perf_counter()
        practice_response = client.post(
            "/api/practices/upload",
            files={"file": ("practice.mid", practice_midi, "audio/midi")},
        )
        upload_elapsed = perf_counter() - upload_start
        assert practice_response.status_code == 202
        assert upload_elapsed < 8.0
        practice_id = practice_response.json()["practice_id"]

        segment_response = client.post(
            f"/api/practices/{practice_id}/segments",
            json={"reference_id": reference_id, "start_time": 0.0, "end_time": 10000.0},
        )
        assert segment_response.status_code == 200
        segment_id = segment_response.json()["segments"][0]["segment_id"]

        window_start = perf_counter()
        window_response = client.get(
            f"/api/practices/{practice_id}/segments/{segment_id}/notes?start_time=0&end_time=5000"
        )
        window_elapsed = perf_counter() - window_start
        assert window_response.status_code == 200
        payload = window_response.json()
        assert payload["items"]
        assert window_elapsed < 1.5
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_app_sqlite_engine_waits_for_and_does_not_block_on_background_writer():
    """Upload analysis writes from a background thread while requests read.

    Without these settings a reader got "database is locked" (HTTP 500) while
    the analysis transaction was being written.
    """
    from app.db.session import get_engine

    with get_engine().connect() as connection:
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar() == 30_000
        assert connection.exec_driver_sql("PRAGMA cache_size").scalar() == -64 * 1024

from __future__ import annotations

import tempfile

import mido
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_background_session_factory, get_db
from app.services.practice_ingestion_service import consolidate_overlapping_recognitions
from app.db.models import Base, PerformanceNote, PracticeSession, ReferencePiece, Segment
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
    # Background analysis (BackgroundTasks) must use the same in-memory engine.
    app.dependency_overrides[get_background_session_factory] = lambda: TestingSessionLocal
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
        # TestClient runs BackgroundTasks before returning, so analysis is done.
        assert list_payload["items"][0]["status"] == "ready"
        assert list_payload["items"][0]["error_message"] is None

        detail_response = client.get(f"/api/practices/{practice_id}")
        assert detail_response.status_code == 200
        detail_payload = detail_response.json()
        assert detail_payload["practice_id"] == practice_id
        assert detail_payload["filename"] == "practice.mid"
        assert len(detail_payload["notes"]) == 6
        assert detail_payload["status"] == "ready"
        assert detail_payload["error_message"] is None
        assert len(detail_payload["segments"]) >= 1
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
        assert performance_payload["practice_filename"] == "practice.mid"
        assert performance_payload["reference_title"] == client.get(f"/api/references/{reference_id}").json()["title"]
        assert len(performance_payload["reference_notes"]) >= 4
        assert len(performance_payload["performance_notes"]) >= 1

        segment_performance = client.get(f"/api/practices/{practice_id}/segments/{segment_id}/performance").json()
        assert segment_performance["practice_filename"] == "practice.mid"
        assert segment_performance["reference_title"] == performance_payload["reference_title"]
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


def _make_practice_and_two_references(db):
    practice = PracticeSession(filename="practice.mid", duration_ms=2000.0)
    reference_a = ReferencePiece(
        title="G_major_arp_rh", composer="Unknown", file_sha256="a" * 64, coarse_seed_signature=[]
    )
    reference_b = ReferencePiece(
        title="G_major_arp_lh", composer="Unknown", file_sha256="b" * 64, coarse_seed_signature=[]
    )
    db.add_all([practice, reference_a, reference_b])
    db.flush()
    return practice, reference_a, reference_b


def test_consolidate_overlapping_recognitions_keeps_higher_confidence_segment():
    client, app, engine = _build_client_with_test_db()
    try:
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = SessionLocal()
        try:
            practice, reference_a, reference_b = _make_practice_and_two_references(db)
            worse = Segment(
                practice_id=practice.id,
                reference_id=reference_a.id,
                start_time=0.0,
                end_time=2.0,
                confidence_score=0.7,
                aggregate_stats={"alignment_cost": 5.0},
            )
            better = Segment(
                practice_id=practice.id,
                reference_id=reference_b.id,
                start_time=0.05,
                end_time=1.95,
                confidence_score=0.92,
                aggregate_stats={"alignment_cost": 1.2},
            )
            db.add_all([worse, better])
            db.flush()

            dropped = consolidate_overlapping_recognitions(db=db, practice=practice)
            db.commit()

            assert dropped == 1
            remaining = db.query(Segment).filter(Segment.practice_id == practice.id).all()
            assert len(remaining) == 1
            assert remaining[0].reference_id == reference_b.id
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_consolidate_overlapping_recognitions_breaks_confidence_tie_on_alignment_cost():
    client, app, engine = _build_client_with_test_db()
    try:
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = SessionLocal()
        try:
            practice, reference_a, reference_b = _make_practice_and_two_references(db)
            higher_cost = Segment(
                practice_id=practice.id,
                reference_id=reference_a.id,
                start_time=0.0,
                end_time=2.0,
                confidence_score=0.85,
                aggregate_stats={"alignment_cost": 4.0},
            )
            lower_cost = Segment(
                practice_id=practice.id,
                reference_id=reference_b.id,
                start_time=0.0,
                end_time=2.0,
                confidence_score=0.85,
                aggregate_stats={"alignment_cost": 0.5},
            )
            db.add_all([higher_cost, lower_cost])
            db.flush()

            dropped = consolidate_overlapping_recognitions(db=db, practice=practice)
            db.commit()

            assert dropped == 1
            remaining = db.query(Segment).filter(Segment.practice_id == practice.id).all()
            assert len(remaining) == 1
            assert remaining[0].reference_id == reference_b.id
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_consolidate_overlapping_recognitions_leaves_barely_overlapping_segments():
    client, app, engine = _build_client_with_test_db()
    try:
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = SessionLocal()
        try:
            practice, reference_a, reference_b = _make_practice_and_two_references(db)
            first = Segment(
                practice_id=practice.id,
                reference_id=reference_a.id,
                start_time=0.0,
                end_time=2.0,
                confidence_score=0.8,
                aggregate_stats={"alignment_cost": 2.0},
            )
            # Only a sliver of overlap (0.1s of a 2s span) -- well below the
            # "mostly overlaps" threshold, so both should survive.
            second = Segment(
                practice_id=practice.id,
                reference_id=reference_b.id,
                start_time=1.9,
                end_time=3.9,
                confidence_score=0.9,
                aggregate_stats={"alignment_cost": 1.0},
            )
            db.add_all([first, second])
            db.flush()

            dropped = consolidate_overlapping_recognitions(db=db, practice=practice)
            db.commit()

            assert dropped == 0
            remaining = db.query(Segment).filter(Segment.practice_id == practice.id).all()
            assert len(remaining) == 2
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_practice_delete_removes_practice_and_recomputes_reference_stats():
    client, app, engine = _build_client_with_test_db()
    try:
        reference_midi = _build_midi_bytes([60, 62, 64, 65])
        ref_response = client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", reference_midi, "audio/midi")},
        )
        reference_id = ref_response.json()["result"]["reference_id"]

        practice_midi = _build_midi_bytes([60, 62, 64, 65])
        upload_response = client.post(
            "/api/practices/upload",
            files={"file": ("practice.mid", practice_midi, "audio/midi")},
        )
        practice_id = upload_response.json()["practice_id"]

        list_response = client.get("/api/practices")
        assert list_response.json()["total"] == 1

        delete_response = client.delete(f"/api/practices/{practice_id}")
        assert delete_response.status_code == 204

        list_response = client.get("/api/practices")
        assert list_response.json()["total"] == 0

        detail_response = client.get(f"/api/practices/{practice_id}")
        assert detail_response.status_code == 404

        reference_detail = client.get(f"/api/references/{reference_id}")
        assert reference_detail.status_code == 200
        assert reference_detail.json()["performance_history"] == []

        second_delete = client.delete(f"/api/practices/{practice_id}")
        assert second_delete.status_code == 404
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()



def _setup_practice_with_segment(client):
    reference_midi = _build_midi_bytes([60, 62, 64, 65])
    ref_response = client.post(
        "/api/references/upload",
        files={"file": ("reference.mid", reference_midi, "audio/midi")},
    )
    reference_id = ref_response.json()["result"]["reference_id"]
    upload_response = client.post(
        "/api/practices/upload",
        files={"file": ("practice.mid", _build_midi_bytes([60, 63, 64, 65]), "audio/midi")},
    )
    practice_id = upload_response.json()["practice_id"]
    seg_response = client.post(
        f"/api/practices/{practice_id}/segments",
        json={"reference_id": reference_id, "start_time": 0.0, "end_time": 1800.0},
    )
    assert seg_response.status_code == 200
    return practice_id, reference_id, seg_response.json()["segments"][0]["segment_id"]


def test_duplicate_practice_upload_returns_409_with_existing_id():
    client, app, engine = _build_client_with_test_db()
    try:
        content = _build_midi_bytes([60, 62, 64])
        first = client.post("/api/practices/upload", files={"file": ("a.mid", content, "audio/midi")})
        assert first.status_code == 202
        practice_id = first.json()["practice_id"]

        second = client.post("/api/practices/upload", files={"file": ("renamed.mid", content, "audio/midi")})
        assert second.status_code == 409
        body = second.json()
        assert body["error"] == "duplicate_practice"
        assert practice_id in body["message"]

        with sessionmaker(bind=engine)() as db:
            rows = db.query(PracticeSession).all()
            assert len(rows) == 1
            assert rows[0].file_sha256 is not None and len(rows[0].file_sha256) == 64
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_segment_edit_with_missing_file_returns_409_and_keeps_notes():
    import os

    client, app, engine = _build_client_with_test_db()
    try:
        practice_id, reference_id, segment_id = _setup_practice_with_segment(client)
        SessionLocal = sessionmaker(bind=engine)
        with SessionLocal() as db:
            before = db.query(PerformanceNote).filter(PerformanceNote.segment_id == segment_id).count()
            audio_path = db.get(PracticeSession, practice_id).audio_url
            n_segments = db.query(Segment).count()
            orig_end = db.get(Segment, segment_id).end_time
        assert before > 0
        os.remove(audio_path)

        detail = client.get(f"/api/practices/{practice_id}")
        assert detail.status_code == 200
        assert detail.json()["source_file_missing"] is True

        put = client.put(
            f"/api/practices/{practice_id}/segments/{segment_id}",
            json={"reference_id": reference_id, "start_time": 0.0, "end_time": 900.0},
        )
        assert put.status_code == 409
        assert put.json()["error"] == "practice_file_missing"

        post = client.post(
            f"/api/practices/{practice_id}/segments",
            json={"reference_id": reference_id, "start_time": 0.0, "end_time": 900.0},
        )
        assert post.status_code == 409
        assert post.json()["error"] == "practice_file_missing"

        with SessionLocal() as db:
            seg = db.get(Segment, segment_id)
            assert seg.end_time == orig_end
            assert db.query(PerformanceNote).filter(PerformanceNote.segment_id == segment_id).count() == before
            assert db.query(Segment).count() == n_segments
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_practice_detail_source_file_present_flag_false():
    client, app, engine = _build_client_with_test_db()
    try:
        upload = client.post(
            "/api/practices/upload", files={"file": ("p.mid", _build_midi_bytes([60, 62]), "audio/midi")}
        )
        detail = client.get(f"/api/practices/{upload.json()['practice_id']}")
        assert detail.json()["source_file_missing"] is False
        # The stored file path is a server filesystem path; it must not leak.
        assert "audio_url" not in detail.json()
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _delete_practice_with_audio_url(audio_url_factory):
    client, app, engine = _build_client_with_test_db()
    try:
        client.post(
            "/api/references/upload",
            files={"file": ("reference.mid", _build_midi_bytes([60, 62]), "audio/midi")},
        )
        upload = client.post(
            "/api/practices/upload",
            files={"file": ("practice.mid", _build_midi_bytes([60, 62]), "audio/midi")},
        )
        practice_id = upload.json()["practice_id"]
        from app.db.models import PracticeSession

        from sqlalchemy.orm import Session

        with Session(engine) as s:
            practice = s.get(PracticeSession, practice_id)
            target = audio_url_factory(practice.audio_url)
            practice.audio_url = str(target)
            s.commit()
        assert client.delete(f"/api/practices/{practice_id}").status_code == 204
        return target
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_practice_delete_keeps_file_outside_upload_dir(tmp_path):
    outside = tmp_path / "original.mid"
    outside.write_bytes(b"orig")
    target = _delete_practice_with_audio_url(lambda _stored: outside)
    assert target.exists()


def test_practice_delete_removes_file_inside_upload_dir():
    from pathlib import Path

    target = _delete_practice_with_audio_url(lambda stored: Path(stored))
    assert not target.exists()


def test_practice_upload_marks_failed_when_background_analysis_raises(monkeypatch):
    from app.api.routes import practices as practices_routes

    def _boom(db, *, practice, notes):
        # Write something first so the test also proves the rollback.
        db.add(Segment(practice_id=practice.id, reference_id="missing-ref", start_time=0.0, end_time=1.0))
        db.flush()
        raise RuntimeError("segmentation exploded")

    # The route module imported analyze_practice by name; patch it there.
    monkeypatch.setattr(practices_routes, "analyze_practice", _boom)
    client, app, engine = _build_client_with_test_db()
    try:
        upload = client.post(
            "/api/practices/upload", files={"file": ("p.mid", _build_midi_bytes([60, 62, 64]), "audio/midi")}
        )
        assert upload.status_code == 202
        practice_id = upload.json()["practice_id"]

        detail = client.get(f"/api/practices/{practice_id}").json()
        assert detail["status"] == "failed"
        assert "segmentation exploded" in detail["error_message"]
        assert detail["segments"] == []
        assert len(detail["notes"]) == 3

        listed = client.get("/api/practices").json()["items"][0]
        assert listed["status"] == "failed"
        assert "segmentation exploded" in listed["error_message"]

        with sessionmaker(bind=engine)() as db:
            assert db.query(Segment).count() == 0

        # Re-uploading the same file is still a duplicate, and says why.
        again = client.post(
            "/api/practices/upload", files={"file": ("p.mid", _build_midi_bytes([60, 62, 64]), "audio/midi")}
        )
        assert again.status_code == 409
        body = again.json()
        assert body["error"] == "duplicate_practice"
        assert practice_id in body["message"]
        assert "failed" in body["message"]
        assert "Delete" in body["message"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_corrupt_practice_upload_returns_4xx_and_leaves_no_file():
    from app.api.routes import practices as practices_routes

    client, app, engine = _build_client_with_test_db()
    try:
        upload_root = practices_routes._storage_service.root_dir
        before = set(upload_root.iterdir())
        response = client.post(
            "/api/practices/upload", files={"file": ("bad.mid", b"definitely not midi", "audio/midi")}
        )
        assert 400 <= response.status_code < 500
        assert set(upload_root.iterdir()) == before
        with sessionmaker(bind=engine)() as db:
            assert db.query(PracticeSession).count() == 0
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_startup_marks_processing_practices_as_interrupted():
    """The lifespan hook runs after migrations against the (temp) app database."""
    from app.db.session import get_session_factory
    from app.services.practice_ingestion_service import INTERRUPTED_BY_RESTART_MESSAGE

    with TestClient(create_app()):
        pass  # first start: migrate the temp test database to head
    session_factory = get_session_factory()
    with session_factory() as db:
        db.add(PracticeSession(id="p-stuck", filename="stuck.mid", duration_ms=1.0, status="processing"))
        db.add(PracticeSession(id="p-ok", filename="ok.mid", duration_ms=1.0, status="ready"))
        db.commit()
    try:
        with TestClient(create_app()):
            pass
        with session_factory() as db:
            stuck = db.get(PracticeSession, "p-stuck")
            assert stuck.status == "failed"
            assert stuck.error_message == INTERRUPTED_BY_RESTART_MESSAGE
            ok = db.get(PracticeSession, "p-ok")
            assert ok.status == "ready"
            assert ok.error_message is None
    finally:
        with session_factory() as db:
            db.query(PracticeSession).filter(PracticeSession.id.in_(["p-stuck", "p-ok"])).delete()
            db.commit()


def test_practice_status_endpoint_reports_processing_ready_failed_and_404():
    from sqlalchemy.orm import Session

    client, app, engine = _build_client_with_test_db()
    try:
        with Session(engine) as s:
            s.add(PracticeSession(id="p-proc", filename="a.mid", duration_ms=1.0, status="processing"))
            s.add(
                PracticeSession(
                    id="p-bad", filename="b.mid", duration_ms=1.0, status="failed", error_message="boom"
                )
            )
            s.add(PracticeSession(id="p-ok", filename="c.mid", duration_ms=1.0, status="ready"))
            s.commit()

        assert client.get("/api/practices/p-proc/status").json() == {
            "id": "p-proc",
            "status": "processing",
            "error_message": None,
        }
        assert client.get("/api/practices/p-bad/status").json() == {
            "id": "p-bad",
            "status": "failed",
            "error_message": "boom",
        }
        ok = client.get("/api/practices/p-ok/status")
        assert ok.status_code == 200
        assert ok.json()["status"] == "ready"
        assert set(ok.json()) == {"id", "status", "error_message"}

        missing = client.get("/api/practices/nope/status")
        assert missing.status_code == 404
        assert missing.json()["error"] == "practice_not_found"
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()

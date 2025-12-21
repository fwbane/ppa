from fastapi.testclient import TestClient

from src import api as api_module


def _build_sample_session():
    return {
        "id": 1,
        "spans": [
            {
                "analysis_results": {
                    "reference_notes": [
                        {
                            "pitch": 60,
                            "start_time": 1.0,
                            "end_time": 1.5,
                            "velocity": 70,
                        }
                    ],
                    "notes": [
                        {
                            "pitch": 60,
                            "start_time": 0.95,
                            "end_time": 1.45,
                            "velocity": 85,
                            "match_type": "matched",
                            "signed_timing_error": 0.08,
                            "pitch_mismatch_error": 0,
                            "ref_note_index": 0,
                        }
                    ],
                }
            }
        ],
    }


def test_visualization_endpoint_timing(monkeypatch):
    session_payload = _build_sample_session()

    def fake_get_session_by_id(session_id, db_path):
        return session_payload

    monkeypatch.setattr(api_module, "get_session_by_id", fake_get_session_by_id)
    client = TestClient(api_module.app)

    response = client.get("/api/sessions/1/performances/0/visualization?type=timing")

    assert response.status_code == 200
    data = response.json()
    assert data["visualization_type"] == "timing"
    assert data["reference_notes"][0]["color"] == "#e0e0e0"
    assert data["performance_notes"][0]["color"] == "#ff5252"  # over 50ms late -> red
    assert "hover_text" in data["performance_notes"][0]


def test_visualization_endpoint_dynamics(monkeypatch):
    session_payload = _build_sample_session()
    session_payload["spans"][0]["analysis_results"]["notes"][0]["velocity"] = 40

    def fake_get_session_by_id(session_id, db_path):
        return session_payload

    monkeypatch.setattr(api_module, "get_session_by_id", fake_get_session_by_id)
    client = TestClient(api_module.app)

    response = client.get("/api/sessions/1/performances/0/visualization?type=dynamics")

    assert response.status_code == 200
    data = response.json()
    assert data["visualization_type"] == "dynamics"
    assert data["performance_notes"][0]["color"] == "#42a5f5"  # softer than reference


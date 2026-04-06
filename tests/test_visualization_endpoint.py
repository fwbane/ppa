from fastapi.testclient import TestClient

from src import api as api_module
from src.routers import dependencies as dep_module
from src.visualization import VisualizationResponse, VisualizationType
def test_visualization_endpoint_timing(monkeypatch):
    def fake_build_performance_visualization(session_id, performance_id, visualization_type):
        assert session_id == 1
        assert performance_id == 0
        assert visualization_type == VisualizationType.TIMING
        return VisualizationResponse(
            visualization_type=VisualizationType.TIMING,
            reference_notes=[
                {
                    "pitch": 60,
                    "start_time": 1.0,
                    "end_time": 1.5,
                    "velocity": 70,
                    "color": "#e0e0e0",
                    "opacity": 1.0,
                    "hover_text": "Reference note",
                }
            ],
            performance_notes=[
                {
                    "pitch": 60,
                    "start_time": 0.95,
                    "end_time": 1.45,
                    "velocity": 85,
                    "color": "#ff5252",
                    "opacity": 1.0,
                    "hover_text": "Performance note",
                }
            ],
        )

    monkeypatch.setattr(
        dep_module.visualization_service,
        "build_performance_visualization",
        fake_build_performance_visualization,
    )
    client = TestClient(api_module.app)

    response = client.get("/api/sessions/1/performances/0/visualization?type=timing")

    assert response.status_code == 200
    data = response.json()
    assert data["visualization_type"] == "timing"
    assert data["reference_notes"][0]["color"] == "#e0e0e0"
    assert data["performance_notes"][0]["color"] == "#ff5252"
    assert "hover_text" in data["performance_notes"][0]


def test_visualization_endpoint_dynamics(monkeypatch):
    def fake_build_performance_visualization(session_id, performance_id, visualization_type):
        assert session_id == 1
        assert performance_id == 0
        assert visualization_type == VisualizationType.DYNAMICS
        return VisualizationResponse(
            visualization_type=VisualizationType.DYNAMICS,
            reference_notes=[],
            performance_notes=[
                {
                    "pitch": 60,
                    "start_time": 0.95,
                    "end_time": 1.45,
                    "velocity": 40,
                    "color": "#42a5f5",
                    "opacity": 1.0,
                    "hover_text": "Dynamics",
                }
            ],
        )

    monkeypatch.setattr(
        dep_module.visualization_service,
        "build_performance_visualization",
        fake_build_performance_visualization,
    )
    client = TestClient(api_module.app)

    response = client.get("/api/sessions/1/performances/0/visualization?type=dynamics")

    assert response.status_code == 200
    data = response.json()
    assert data["visualization_type"] == "dynamics"
    assert data["performance_notes"][0]["color"] == "#42a5f5"


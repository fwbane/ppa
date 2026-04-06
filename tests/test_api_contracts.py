from fastapi.testclient import TestClient

from src import api as api_module
from src.routers import dependencies as dep_module


def test_root_and_health_endpoints():
    client = TestClient(api_module.app)
    root_response = client.get("/")
    health_response = client.get("/health")

    assert root_response.status_code == 200
    assert "version" in root_response.json()
    assert health_response.status_code == 200
    assert health_response.json()["status"] == "healthy"


def test_get_sessions_contract(monkeypatch):
    expected = [{"id": 7, "filename": "example.mid"}]

    def fake_list_sessions():
        return expected

    monkeypatch.setattr(dep_module.session_service, "list_sessions", fake_list_sessions)
    client = TestClient(api_module.app)
    response = client.get("/api/sessions")

    assert response.status_code == 200
    assert response.json() == expected

from fastapi.testclient import TestClient

from app.main import create_app


def test_health_endpoint_returns_service_metadata(monkeypatch):
    monkeypatch.setenv("BACKEND_SERVICE_NAME", "health-check-backend")
    monkeypatch.setenv("BACKEND_SERVICE_VERSION", "1.2.3")
    monkeypatch.setenv("BACKEND_ENVIRONMENT", "staging")

    from app.core.config import get_settings

    get_settings.cache_clear()

    client = TestClient(create_app())
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "health-check-backend",
        "version": "1.2.3",
        "environment": "staging",
    }

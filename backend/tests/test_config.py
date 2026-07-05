from pydantic import ValidationError

from app.core.config import Settings, get_settings


def test_settings_defaults(monkeypatch):
    monkeypatch.delenv("BACKEND_SERVICE_NAME", raising=False)
    monkeypatch.delenv("BACKEND_SERVICE_VERSION", raising=False)
    monkeypatch.delenv("BACKEND_ENVIRONMENT", raising=False)
    monkeypatch.delenv("BACKEND_API_PREFIX", raising=False)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.service_name == "midi-backend"
    assert settings.service_version == "0.1.0"
    assert settings.environment == "local"
    assert settings.api_prefix == "/api"


def test_settings_overrides(monkeypatch):
    monkeypatch.setenv("BACKEND_SERVICE_NAME", "test-backend")
    monkeypatch.setenv("BACKEND_SERVICE_VERSION", "9.9.9")
    monkeypatch.setenv("BACKEND_ENVIRONMENT", "dev")
    monkeypatch.setenv("BACKEND_API_PREFIX", "/v2")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.service_name == "test-backend"
    assert settings.service_version == "9.9.9"
    assert settings.environment == "dev"
    assert settings.api_prefix == "/v2"


def test_settings_validation_rejects_invalid_api_prefix(monkeypatch):
    monkeypatch.setenv("BACKEND_API_PREFIX", "v2")
    get_settings.cache_clear()

    try:
        get_settings()
    except ValidationError:
        return

    raise AssertionError("Expected invalid api_prefix to raise ValidationError")

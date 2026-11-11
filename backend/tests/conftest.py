from __future__ import annotations

import pytest

from app.api.routes import practices as practices_routes
from app.services.storage import StorageService


@pytest.fixture(autouse=True)
def _isolated_practice_upload_dir(tmp_path, monkeypatch):
    """Keep test uploads out of the real backend/uploads directory."""
    monkeypatch.setattr(practices_routes, "_storage_service", StorageService(str(tmp_path / "uploads")))

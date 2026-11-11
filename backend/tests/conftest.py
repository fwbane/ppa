from __future__ import annotations

import os
import tempfile

_TEST_STATE_DIR = tempfile.mkdtemp(prefix="ppa-tests-")
# Must be set before any app import: get_settings()/get_engine() are lru_cached
# and practices.py builds its StorageService at import time.
os.environ["BACKEND_DATABASE_URL"] = f"sqlite:///{_TEST_STATE_DIR}/test.db"
os.environ["BACKEND_UPLOAD_DIR"] = f"{_TEST_STATE_DIR}/uploads"

import pytest

from app.api.routes import practices as practices_routes
from app.services.storage import StorageService


@pytest.fixture(autouse=True)
def _isolated_practice_upload_dir(tmp_path, monkeypatch):
    """Keep test uploads out of the real backend/uploads directory."""
    monkeypatch.setattr(practices_routes, "_storage_service", StorageService(str(tmp_path / "uploads")))

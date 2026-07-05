from __future__ import annotations

import pytest

from app.services.storage import StorageService


def test_storage_service_saves_upload(tmp_path):
    service = StorageService(str(tmp_path))
    result = service.save_practice_upload("take.mid", b"midi-bytes")

    assert result.original_filename == "take.mid"
    assert result.size_bytes == len(b"midi-bytes")
    assert (tmp_path / result.storage_key).exists()


def test_storage_service_rejects_empty_content(tmp_path):
    service = StorageService(str(tmp_path))
    with pytest.raises(ValueError):
        service.save_practice_upload("empty.mid", b"")

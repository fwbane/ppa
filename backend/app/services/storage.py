"""Storage helpers for raw MIDI uploads."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class StoredUpload:
    """Metadata returned after persisting a user upload."""

    storage_key: str
    absolute_path: str
    original_filename: str
    size_bytes: int


class StorageService:
    """Simple local filesystem storage abstraction."""

    def __init__(self, root_dir: str):
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def save_practice_upload(self, filename: str, content: bytes) -> StoredUpload:
        if not content:
            raise ValueError("Upload content is empty.")

        safe_name = Path(filename).name if filename else "upload.mid"
        storage_key = f"{uuid4()}_{safe_name}"
        destination = self.root_dir / storage_key
        destination.write_bytes(content)

        return StoredUpload(
            storage_key=storage_key,
            absolute_path=str(destination.resolve()),
            original_filename=safe_name,
            size_bytes=len(content),
        )

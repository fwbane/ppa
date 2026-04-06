from __future__ import annotations

"""Reference repository encapsulating database calls."""

from typing import Any

from ..db_manager import (
    DB_PATH,
    add_reference_midi,
    get_aggregate_note_statistics,
    get_all_references,
    get_note_statistics,
    get_reference_by_id,
    get_reference_notes,
    get_reference_statistics,
    update_reference,
)


class ReferenceRepository:
    """Repository for reference-related persistence operations."""

    def __init__(self, db_path: str = DB_PATH) -> None:
        self.db_path = db_path

    def list(self) -> list[dict[str, Any]]:
        return get_all_references(self.db_path)

    def get(self, reference_id: int) -> dict[str, Any] | None:
        return get_reference_by_id(reference_id, self.db_path)

    def add(
        self,
        filepath: str,
        title: str,
        composer: str,
        performer: str,
    ) -> int:
        return add_reference_midi(
            filepath=filepath,
            title=title,
            composer=composer,
            performer=performer,
            db_path=self.db_path,
        )

    def update(
        self,
        reference_id: int,
        title: str | None,
        composer: str | None,
        performer: str | None,
    ) -> bool:
        return update_reference(
            reference_id=reference_id,
            title=title,
            composer=composer,
            performer=performer,
            db_path=self.db_path,
        )

    def stats(self, reference_id: int) -> dict[str, Any] | None:
        return get_reference_statistics(reference_id, self.db_path)

    def note_stats(self, reference_id: int, ref_note_index: int) -> dict[str, Any] | None:
        return get_note_statistics(reference_id, ref_note_index, self.db_path)

    def aggregate_note_stats(self, reference_id: int) -> list[dict[str, Any]]:
        return get_aggregate_note_statistics(reference_id, self.db_path) or []

    def notes(self, reference_id: int) -> list[dict[str, Any]]:
        return get_reference_notes(reference_id, self.db_path)

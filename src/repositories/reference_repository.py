"""Reference repository encapsulating database calls."""

from __future__ import annotations

import builtins
from typing import Any, cast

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

    def list(self) -> builtins.list[dict[str, Any]]:
        return cast(builtins.list[dict[str, Any]], get_all_references(self.db_path))

    def get(self, reference_id: int) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            get_reference_by_id(reference_id, self.db_path),
        )

    def add(
        self,
        filepath: str,
        title: str,
        composer: str,
        performer: str,
    ) -> int:
        return cast(
            int,
            add_reference_midi(
                filepath=filepath,
                title=title,
                composer=composer,
                performer=performer,
                db_path=self.db_path,
            ),
        )

    def update(
        self,
        reference_id: int,
        title: str | None,
        composer: str | None,
        performer: str | None,
    ) -> bool:
        return cast(
            bool,
            update_reference(
                reference_id=reference_id,
                title=title,
                composer=composer,
                performer=performer,
                db_path=self.db_path,
            ),
        )

    def stats(self, reference_id: int) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            get_reference_statistics(reference_id, self.db_path),
        )

    def note_stats(
        self, reference_id: int, ref_note_index: int
    ) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            get_note_statistics(reference_id, ref_note_index, self.db_path),
        )

    def aggregate_note_stats(self, reference_id: int) -> builtins.list[dict[str, Any]]:
        return cast(
            builtins.list[dict[str, Any]],
            get_aggregate_note_statistics(reference_id, self.db_path) or [],
        )

    def notes(self, reference_id: int) -> builtins.list[dict[str, Any]]:
        return cast(
            builtins.list[dict[str, Any]],
            get_reference_notes(reference_id, self.db_path),
        )

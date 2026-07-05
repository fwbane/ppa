"""Reference seed/signature generation for coarse alignment."""

from __future__ import annotations

from app.schemas.note import NoteEvent


class ReferenceSeedBuilder:
    """Build deterministic first-N pitch signatures for references."""

    def __init__(self, seed_size: int = 50, local_sort_window_ms: float = 80.0):
        self.seed_size = seed_size
        self.local_sort_window_ms = local_sort_window_ms

    def build_seed_signature(self, notes: list[NoteEvent]) -> list[int]:
        if not notes:
            return []
        ordered = sorted(notes, key=lambda note: (note.onset, note.pitch))
        grouped: list[list[NoteEvent]] = []
        for note in ordered:
            if not grouped:
                grouped.append([note])
                continue
            first_in_group = grouped[-1][0]
            if abs(note.onset - first_in_group.onset) <= self.local_sort_window_ms:
                grouped[-1].append(note)
            else:
                grouped.append([note])

        flattened: list[NoteEvent] = []
        for group in grouped:
            flattened.extend(sorted(group, key=lambda item: (item.pitch, item.onset)))

        return [note.pitch for note in flattened[: self.seed_size]]

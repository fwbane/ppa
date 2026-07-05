"""Utilities for deriving and using measure-level timing anchors."""

from __future__ import annotations

from bisect import bisect_right
from statistics import median

from app.schemas.note import NoteEvent


def infer_meter_from_title(title: str | None) -> tuple[int, int]:
    """Infer a practical default meter for files lacking explicit metadata."""
    normalized = (title or "").lower()
    if "prelude11" in normalized or "12_8" in normalized:
        return (12, 8)
    if "prelude3" in normalized:
        return (3, 8)
    if "prelude7" in normalized:
        return (9, 8)
    if "var2" in normalized or "var6" in normalized:
        return (6, 8)
    if "var4" in normalized or "var5" in normalized:
        return (3, 4)
    if "invention_8" in normalized:
        return (3, 4)
    if "scale" in normalized or "arp" in normalized:
        return (4, 4)
    return (4, 4)


def reference_measure_starts_ms(
    reference_notes: list[NoteEvent],
    *,
    reference_title: str | None = None,
    timing_metadata: dict[str, object] | None = None,
) -> list[float]:
    """Return monotonically increasing reference measure starts in milliseconds."""
    if not reference_notes:
        return [0.0]

    if timing_metadata:
        starts = _starts_from_metadata(timing_metadata)
        if len(starts) >= 2:
            return _clamp_and_extend_starts(starts, reference_notes)

    meter = infer_meter_from_title(reference_title)
    inferred = _infer_starts_from_notes(reference_notes, meter=meter)
    return _clamp_and_extend_starts(inferred, reference_notes)


def assign_measure_index(onset_ms: float, starts_ms: list[float]) -> int:
    if not starts_ms:
        return 0
    return max(0, bisect_right(starts_ms, onset_ms) - 1)


def assign_measure_indices(notes: list[NoteEvent], starts_ms: list[float]) -> list[int]:
    return [assign_measure_index(note.onset, starts_ms) for note in notes]


def build_measure_anchor_pitches(notes: list[NoteEvent], starts_ms: list[float]) -> list[int]:
    """Select the first note pitch per measure as downbeat anchors."""
    if not notes or not starts_ms:
        return []
    anchors: list[int] = []
    ordered = sorted(notes, key=lambda note: (note.onset, note.pitch))
    cursor = 0
    for measure_start in starts_ms:
        while cursor < len(ordered) and ordered[cursor].onset < measure_start:
            cursor += 1
        if cursor >= len(ordered):
            break
        anchors.append(int(ordered[cursor].pitch))
    return anchors


def _starts_from_metadata(timing_metadata: dict[str, object]) -> list[float]:
    raw = timing_metadata.get("measure_starts_ms", [])
    if not isinstance(raw, list):
        return []
    starts: list[float] = []
    for item in raw:
        try:
            starts.append(float(item))
        except (TypeError, ValueError):
            continue
    starts = sorted({round(value, 6) for value in starts if value >= 0.0})
    return starts


def _infer_starts_from_notes(notes: list[NoteEvent], meter: tuple[int, int]) -> list[float]:
    ordered = sorted(notes, key=lambda note: (note.onset, note.pitch))
    if not ordered:
        return [0.0]
    unique_onsets = sorted({round(note.onset, 6) for note in ordered})
    positive_diffs = [
        unique_onsets[idx] - unique_onsets[idx - 1]
        for idx in range(1, len(unique_onsets))
        if unique_onsets[idx] - unique_onsets[idx - 1] > 1e-6
    ]
    beat_ms = median(positive_diffs) if positive_diffs else 500.0
    numerator, denominator = meter
    beats_per_measure = max((numerator * 4.0) / max(float(denominator), 1.0), 1.0)
    measure_ms = max(beat_ms * beats_per_measure, beat_ms)
    start = max(min(note.onset for note in ordered), 0.0)
    end = max(note.onset + note.duration for note in ordered)
    starts = [0.0]
    cursor = start
    if cursor > 1e-6:
        starts = [0.0, round(cursor, 6)]
    while cursor <= end + measure_ms:
        starts.append(round(cursor, 6))
        cursor += measure_ms
    return sorted({round(value, 6) for value in starts})


def _clamp_and_extend_starts(starts: list[float], notes: list[NoteEvent]) -> list[float]:
    if not starts:
        return [0.0]
    end = max(note.onset + note.duration for note in notes)
    deduped = sorted({round(max(value, 0.0), 6) for value in starts})
    if deduped[0] > 0.0:
        deduped.insert(0, 0.0)
    if len(deduped) == 1:
        deduped.append(round(end + 1.0, 6))
        return deduped
    if deduped[-1] < end:
        tail = deduped[-1] - deduped[-2]
        step = tail if tail > 1e-6 else max((end - deduped[-1]), 1.0)
        deduped.append(round(end + step, 6))
    return deduped

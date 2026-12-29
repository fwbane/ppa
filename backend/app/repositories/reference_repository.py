"""Repository queries for reference pagination and historical aggregates."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from statistics import fmean, pstdev

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import PerformanceNote, PracticeSession, ReferencePiece, Segment

# Same window as the per-take score (metrics.compute_togetherness_score).
_CLUSTER_WINDOW_MS = 50.0

# Modes whose per-note value is signed; the trend averages magnitude so early
# and late notes do not cancel each other out.
_ABS_TREND_MODES = frozenset({"timing", "pitch", "duration"})

_TREND_METRIC_COLUMN_BY_MODE = {
    "timing": PerformanceNote.signed_timing_error,
    "pitch": PerformanceNote.pitch_mismatch_error,
    "duration": PerformanceNote.duration_error,
    "jerkiness": PerformanceNote.dynamic_jerkiness,
    "tempo_evenness": PerformanceNote.tempo_evenness,
    "error_cost": PerformanceNote.error_cost,
}


class ReferenceRepository:
    """Persistence queries that power reference-library summaries and trends."""

    def __init__(self, db: Session):
        self.db = db

    def get_paginated_references(self, limit: int = 50, offset: int = 0) -> tuple[list[ReferencePiece], int]:
        """Return reference pieces in created-order with total count."""
        bounded_limit = max(1, min(limit, 500))
        bounded_offset = max(0, offset)

        items = self.db.scalars(
            select(ReferencePiece)
            .order_by(ReferencePiece.created_at.desc(), ReferencePiece.id.desc())
            .limit(bounded_limit)
            .offset(bounded_offset)
        ).all()
        total = int(self.db.scalar(select(func.count()).select_from(ReferencePiece)) or 0)
        return items, total

    def get_historical_note_averages(self, reference_id: str) -> list[dict[str, float | int | None]]:
        """Aggregate historical metric rollups grouped by mapped reference-note index.

        Re-scans and re-aggregates PerformanceNote rows from scratch -- called
        only from practices.py's _recompute_reference_note_averages on
        segment write/delete, which persists the result on
        ReferencePiece.note_averages. get_reference_detail reads that
        persisted field directly rather than calling this on every request.
        """
        rows = self.db.execute(
            select(
                PerformanceNote.mapped_ref_note_index,
                PerformanceNote.error_cost,
                PerformanceNote.signed_timing_error,
                PerformanceNote.chord_offset,
                PerformanceNote.dynamic_jerkiness,
                PerformanceNote.tempo_evenness,
                PerformanceNote.pitch_mismatch_error,
                PerformanceNote.velocity,
                PerformanceNote.duration_error,
            )
            .join(Segment, Segment.id == PerformanceNote.segment_id)
            .where(Segment.reference_id == reference_id)
            .where(PerformanceNote.mapped_ref_note_index.is_not(None))
        ).all()
        if not rows:
            return []

        grouped: dict[int, list] = defaultdict(list)
        for row in rows:
            ref_note_index = row[0]
            if ref_note_index is None:
                continue
            grouped[int(ref_note_index)].append(row)

        results: list[dict[str, float | int | None]] = []
        for ref_note_index, values in sorted(grouped.items()):
            error_costs = [float(row[1]) for row in values if row[1] is not None]
            timing_errors = [float(row[2]) for row in values if row[2] is not None]
            jerkiness = [float(row[4]) for row in values if row[4] is not None]
            tempo_evenness = [float(row[5]) for row in values if row[5] is not None]
            pitch_mismatches = [float(row[6]) for row in values if row[6] is not None]
            velocities = [float(row[7]) for row in values if row[7] is not None]
            duration_errors = [float(row[8]) for row in values if row[8] is not None]

            # Notes never struck as part of a chord have no togetherness: None,
            # not 0.0, so the UI can tell "alone" from "badly out of sync".
            togetherness_scores = [
                max(0.0, 1.0 - abs(float(row[3])) / _CLUSTER_WINDOW_MS) for row in values if row[3] is not None
            ]

            mean_error = _safe_mean(error_costs)
            stddev_error = float(pstdev(error_costs)) if len(error_costs) > 1 else 0.0
            avg_togetherness = _safe_mean(togetherness_scores) if togetherness_scores else None
            avg_accuracy = max(0.0, 1.0 - min(mean_error, 1.0))

            results.append(
                {
                    "ref_note_index": ref_note_index,
                    "mean_error": mean_error,
                    "stddev_error": stddev_error,
                    "avg_timing_error": _safe_mean(timing_errors),
                    "avg_togetherness": avg_togetherness,
                    # None (not 0.0) when no take measured it: "no data" is not "smooth".
                    "avg_jerkiness": _safe_mean(jerkiness) if jerkiness else None,
                    "avg_tempo_evenness": _safe_mean(tempo_evenness) if tempo_evenness else None,
                    "avg_accuracy": avg_accuracy,
                    "avg_pitch_mismatch": _safe_mean(pitch_mismatches),
                    "avg_velocity": _safe_mean(velocities),
                    "avg_duration_error": _safe_mean(duration_errors),
                }
            )

        return results

    def get_trend_timeline_data(self, reference_id: str, mode: str = "error_cost") -> list[tuple[datetime, float]]:
        """Return day-grouped average metric values for a reference."""
        metric_column = _TREND_METRIC_COLUMN_BY_MODE.get(mode.lower())
        if metric_column is None:
            raise ValueError(f"Unsupported trend mode '{mode}'.")

        rows = self.db.execute(
            select(PracticeSession.performed_at, metric_column)
            .join(Segment, Segment.practice_id == PracticeSession.id)
            .join(PerformanceNote, PerformanceNote.segment_id == Segment.id)
            .where(Segment.reference_id == reference_id)
            .where(metric_column.is_not(None))
            .order_by(PracticeSession.performed_at.asc())
        ).all()
        if not rows:
            return []

        use_magnitude = mode.lower() in _ABS_TREND_MODES
        grouped: dict[date, list[float]] = defaultdict(list)
        for performed_at, metric in rows:
            if metric is None:
                continue
            value = float(metric)
            grouped[performed_at.date()].append(abs(value) if use_magnitude else value)

        timeline: list[tuple[datetime, float]] = []
        for performed_day, values in sorted(grouped.items(), key=lambda item: item[0]):
            timeline.append(
                (
                    datetime.combine(performed_day, datetime.min.time(), tzinfo=timezone.utc),
                    _safe_mean(values),
                )
            )
        return timeline


def _safe_mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(fmean(values))


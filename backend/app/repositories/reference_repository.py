"""Repository queries for reference pagination and historical aggregates."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from statistics import fmean, pstdev

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import PerformanceNote, PracticeSession, ReferencePiece, Segment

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

    def get_historical_note_averages(self, reference_id: str) -> list[dict[str, float | int]]:
        """Aggregate historical metric rollups grouped by mapped reference-note index.

        TODO: this re-scans and re-aggregates PerformanceNote rows from
        scratch on every call. It's a single indexed grouped query (not an
        N+1), so it's left on-the-fly for now, but if a reference's practice
        history grows large this is a good candidate to materialize into a
        per-(reference_id, ref_note_index) aggregate table updated
        incrementally on segment write/delete -- the same precompute pattern
        already applied to Segment/PracticeSession/ReferencePiece.aggregate_stats
        (see practices.py's _recompute_*_aggregate_stats).
        """
        rows = self.db.execute(
            select(
                PerformanceNote.mapped_ref_note_index,
                PerformanceNote.error_cost,
                PerformanceNote.signed_timing_error,
                PerformanceNote.cluster_id,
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

        results: list[dict[str, float | int]] = []
        for ref_note_index, values in sorted(grouped.items()):
            error_costs = [float(row[1]) for row in values if row[1] is not None]
            timing_errors = [float(row[2]) for row in values if row[2] is not None]
            cluster_ids = [int(row[3]) for row in values if row[3] is not None]
            jerkiness = [float(row[4]) for row in values if row[4] is not None]
            tempo_evenness = [float(row[5]) for row in values if row[5] is not None]
            pitch_mismatches = [float(row[6]) for row in values if row[6] is not None]
            velocities = [float(row[7]) for row in values if row[7] is not None]
            duration_errors = [float(row[8]) for row in values if row[8] is not None]

            mean_error = _safe_mean(error_costs)
            stddev_error = float(pstdev(error_costs)) if len(error_costs) > 1 else 0.0
            avg_togetherness = _safe_mean([1.0 for _ in cluster_ids]) if cluster_ids else 0.0
            avg_accuracy = max(0.0, 1.0 - min(mean_error, 1.0))

            results.append(
                {
                    "ref_note_index": ref_note_index,
                    "mean_error": mean_error,
                    "stddev_error": stddev_error,
                    "avg_timing_error": _safe_mean(timing_errors),
                    "avg_togetherness": avg_togetherness,
                    "avg_jerkiness": _safe_mean(jerkiness),
                    "avg_tempo_evenness": _safe_mean(tempo_evenness),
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

        grouped: dict[date, list[float]] = defaultdict(list)
        for performed_at, metric in rows:
            if metric is None:
                continue
            grouped[performed_at.date()].append(float(metric))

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


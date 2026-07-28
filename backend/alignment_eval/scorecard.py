"""Scorecard schema + checkpoint-to-checkpoint regression diff.

A scorecard is a flat bag of named metrics produced by one run of the eval
over a fixed set of cases. Because the eval is deterministic and offline, two
scorecards from two git checkpoints are directly comparable.

The one piece of real judgment here -- and the reason it lives with the other
correctness-critical code rather than in the CLI -- is ``METRIC_DIRECTIONS``:
whether a metric going *up* is good or bad. Get that wrong and a diff table
cheerfully reports a regression as an improvement. Metric keys are matched by
their trailing component (the part after the last ``.``) so that namespaced
keys like ``tier0.identity.recall`` inherit the direction of ``recall``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

HIGHER_IS_BETTER = frozenset(
    {
        "precision",
        "precision_at_5",
        "recall",
        "coverage",
        "tail_recall",
        "true_positive",
        "ordered_correct",
    }
)
LOWER_IS_BETTER = frozenset(
    {
        "false_match_rate",
        "false_positive",
        "false_negative",
        "violations",
        "violation_rate",
        "raw_violations",
        "target_rank",
        "wall_clock_s",
        "seconds",
    }
)


def metric_direction(key: str) -> int:
    """+1 if higher is better, -1 if lower is better, 0 if neutral/unknown."""
    leaf = key.rsplit(".", 1)[-1]
    if leaf in HIGHER_IS_BETTER:
        return 1
    if leaf in LOWER_IS_BETTER:
        return -1
    return 0


@dataclass(frozen=True)
class Scorecard:
    """A named, timestamped bag of metrics for one eval run."""

    label: str
    metrics: dict[str, float]
    meta: dict = field(default_factory=dict)

    def to_json(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps({"label": self.label, "metrics": self.metrics, "meta": self.meta}, indent=2))

    @classmethod
    def from_json(cls, path: str | Path) -> "Scorecard":
        data = json.loads(Path(path).read_text())
        return cls(label=data.get("label", ""), metrics=data.get("metrics", {}), meta=data.get("meta", {}))


@dataclass(frozen=True)
class MetricDelta:
    key: str
    baseline: float | None
    current: float | None
    direction: int

    @property
    def delta(self) -> float | None:
        if self.baseline is None or self.current is None:
            return None
        return self.current - self.baseline

    @property
    def status(self) -> str:
        """One of: new, dropped, regressed, improved, unchanged, neutral."""
        if self.baseline is None:
            return "new"
        if self.current is None:
            return "dropped"
        change = self.current - self.baseline
        if abs(change) < 1e-9:
            return "unchanged"
        if self.direction == 0:
            return "neutral"
        improved = (change > 0) == (self.direction > 0)
        return "improved" if improved else "regressed"


def diff_scorecards(baseline: Scorecard, current: Scorecard) -> list[MetricDelta]:
    """Row-per-metric comparison, ordered regressions-first for triage."""
    keys = sorted(set(baseline.metrics) | set(current.metrics))
    deltas = [
        MetricDelta(
            key=key,
            baseline=baseline.metrics.get(key),
            current=current.metrics.get(key),
            direction=metric_direction(key),
        )
        for key in keys
    ]
    order = {"regressed": 0, "dropped": 1, "new": 2, "improved": 3, "neutral": 4, "unchanged": 5}
    return sorted(deltas, key=lambda d: (order[d.status], d.key))


def has_regression(deltas: list[MetricDelta]) -> bool:
    return any(delta.status == "regressed" for delta in deltas)

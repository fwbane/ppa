"""Real-data Tier 1/2 checks: hard invariants for coarse identification.

Everything here uses on-disk MIDI (``data/reference``, ``data/performance``),
skipped entirely if those directories are absent -- unlike
``test_alignment_eval.py``, which is hermetic. Tier-0 hard assertions already
live there; this file only asserts the coarse-identification facts that must
hold regardless of the current fine-grained alignment quality
(coverage/monotonicity/tail-recall numbers are tracked in the scorecard, not
asserted here -- see HANDOFF.md and trill_alignment_investigation.md for why
those are soft).

Note: an earlier version of this suite asserted a "repeat detected in the
broken prelude7" wiring check. Investigation showed the broken file's
restart is a short (~9s) replayed passage, not a full second playthrough --
``coarse_align`` correctly absorbs it as one affordable affine-gap insertion
rather than splitting into two matches, so ">=2 coarse matches" was never a
valid invariant for this file. The metric and test were removed rather than
kept as a soft/tracked check with no real invariant behind it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from alignment_eval.manifest import load_manifest
from alignment_eval.runner import (
    PRELUDE7_BROKEN_FILE,
    PRELUDE7_FIXED_FILE,
    load_reference_library,
    run_tier1,
    run_tier2,
)
from app.alignment.dtw_aligner import DTWSequenceAligner

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REFERENCES_DIR = (BACKEND_ROOT / ".." / "data" / "reference").resolve()
PERFORMANCE_DIR = (BACKEND_ROOT / ".." / "data" / "performance").resolve()
MANIFEST_PATH = BACKEND_ROOT / "alignment_eval" / "manifest.yaml"

pytestmark = pytest.mark.skipif(
    not REFERENCES_DIR.is_dir() or not PERFORMANCE_DIR.is_dir(),
    reason="real MIDI data directories not present",
)


@pytest.fixture(scope="module")
def tier1_run() -> dict:
    notes: list[str] = []
    reference_library = load_reference_library(REFERENCES_DIR, notes)
    manifest = load_manifest(MANIFEST_PATH)
    aligner = DTWSequenceAligner()
    run_metrics: dict[str, float] = {}
    boundaries_by_file, practice_notes_by_file = run_tier1(
        aligner, reference_library, PERFORMANCE_DIR, manifest, run_metrics, notes, [0.0]
    )
    run_tier2(aligner, reference_library, boundaries_by_file, practice_notes_by_file, run_metrics, notes)
    return {"metrics": run_metrics, "notes": notes}


def test_scales_file_identification_recall_is_perfect(tier1_run):
    metrics = tier1_run["metrics"]
    assert metrics["tier1.20241004_scales.identification.recall"] == 1.0, tier1_run["notes"]


def test_prelude7_broken_identification_recall_is_perfect(tier1_run):
    key = Path(PRELUDE7_BROKEN_FILE).stem
    metrics = tier1_run["metrics"]
    assert metrics[f"tier1.{key}.identification.recall"] == 1.0, tier1_run["notes"]


def test_prelude7_fixed_identification_recall_is_perfect(tier1_run):
    key = Path(PRELUDE7_FIXED_FILE).stem
    metrics = tier1_run["metrics"]
    assert metrics[f"tier1.{key}.identification.recall"] == 1.0, tier1_run["notes"]



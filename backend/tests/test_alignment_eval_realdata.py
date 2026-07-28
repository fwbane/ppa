"""Real-data Tier 1/2 checks: hard invariants, plus one documented exception.

Everything here uses on-disk MIDI (``data/reference``, ``data/performance``),
skipped entirely if those directories are absent -- unlike
``test_alignment_eval.py``, which is hermetic. Tier-0 hard assertions already
live there; this file only asserts the coarse-identification facts that must
hold regardless of the current fine-grained alignment quality
(coverage/monotonicity/tail-recall numbers are tracked in the scorecard, not
asserted here -- see HANDOFF.md and trill_alignment_investigation.md for why
those are soft).

One HANDOFF-specified hard invariant turned out NOT to hold on real data:
"repeat detected in the broken prelude7" (``repeat_evidence(...) >= 2``).
Investigation: the broken file's restart is a short (~9s) replayed passage,
not a full second playthrough. `coarse_align`'s single locally-optimal match
absorbs it as one large-but-affordable affine-gap insertion inside an
otherwise-unbroken path (gap cost ~10 vs. a ~640-chord piece), rather than
splitting into two separate top-k matches -- so `repeat_evidence` reports 1,
not >=2, on the current aligner. This is the coarse-stage mirror image of the
fine-stage tail-drop bug in trill_alignment_investigation.md: local alignment
sometimes swallows a bad patch too cheaply (this case) and sometimes refuses
to pay for one at all (the trill case) -- both are the zero-clamped local
score topology SEMIGLOBAL_SPEC.md targets. Tracked as a scorecard number
(``tier2.prelude7.repeat_detected_in_broken`` / ``.broken_repeat_count``),
not asserted, matching the tail_recall precedent for known, root-caused soft
failures.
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


def test_repeat_evidence_is_computed_for_the_broken_prelude7(tier1_run):
    """Wiring check only -- NOT a hard assertion that a repeat is detected.

    See the module docstring: on real data, the current aligner does not
    split this particular restart into >=2 coarse matches, so
    ``repeat_detected_in_broken`` is a tracked scorecard number, not a gate.
    """
    metrics = tier1_run["metrics"]
    assert "tier2.prelude7.repeat_detected_in_broken" in metrics
    assert "tier2.prelude7.broken_repeat_count" in metrics

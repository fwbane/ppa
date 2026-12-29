#!/usr/bin/env python3
"""CLI runner for the offline alignment-quality evaluation harness.

Loads the real reference library once, runs Tier 0 (synthetic perturbations
over real references), Tier 1 (manifest-driven identification + coverage on
real practice files) and Tier 2 (prelude7 fixed-vs-broken differential), and
writes one namespaced ``Scorecard`` to ``--out``. With ``--baseline``, also
prints a regression diff table and exits non-zero on any regression -- the
offline, no-server counterpart to the API smoke test in
``alignment_real_data_smoke.py``.

All tier logic and metric definitions live in ``alignment_eval``; this file
is argument parsing, I/O, and reporting only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

# Run as `python scripts/eval_alignment.py`, so sys.path[0] is scripts/ --
# insert the backend root ahead of it so `alignment_eval` and `app` import.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alignment_eval.manifest import load_manifest  # noqa: E402
from alignment_eval.runner import load_reference_library, run_tier0, run_tier1, run_tier2  # noqa: E402
from alignment_eval.scorecard import MetricDelta, Scorecard, diff_scorecards, has_regression  # noqa: E402
from app.alignment.dtw_aligner import DTWSequenceAligner  # noqa: E402

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--references-dir",
        default=str((BACKEND_ROOT / ".." / "data" / "reference").resolve()),
        help="Folder of *.mid references; scores are read from the scores folder beside it "
        "(default: ../data/reference and ../data/scores).",
    )
    parser.add_argument(
        "--performance-dir",
        default=str((BACKEND_ROOT / ".." / "data" / "performance").resolve()),
        help="Folder of *.mid real practice files named in the manifest (default: ../data/performance).",
    )
    parser.add_argument(
        "--manifest",
        default=str(BACKEND_ROOT / "alignment_eval" / "manifest.yaml"),
        help="Tier-1 manifest YAML path.",
    )
    parser.add_argument(
        "--out",
        default=str(BACKEND_ROOT / "alignment_eval" / "scorecard.json"),
        help="Where to write the resulting scorecard JSON.",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="Optional prior scorecard JSON to diff the new run against.",
    )
    return parser.parse_args()


def _print_diff_table(deltas: list[MetricDelta]) -> None:
    def fmt(value: float | None) -> str:
        return f"{value:.4f}" if value is not None else "-"

    header = f"{'key':<55} {'baseline':>10} {'current':>10} {'delta':>10}  status"
    print(header)
    print("-" * len(header))
    for delta in deltas:
        delta_str = f"{delta.delta:+.4f}" if delta.delta is not None else "-"
        print(f"{delta.key:<55} {fmt(delta.baseline):>10} {fmt(delta.current):>10} {delta_str:>10}  {delta.status}")


def main() -> int:
    args = _parse_args()
    references_dir = Path(args.references_dir)
    performance_dir = Path(args.performance_dir)
    manifest_path = Path(args.manifest)
    out_path = Path(args.out)

    if not references_dir.is_dir():
        print(f"[ERROR] references dir not found: {references_dir}", file=sys.stderr)
        return 1

    notes: list[str] = []
    run_metrics: dict[str, float] = {}

    print(f"[eval] loading reference library from {references_dir} ...")
    reference_library = load_reference_library(references_dir, notes)
    print(f"[eval] loaded {len(reference_library)} references")

    aligner = DTWSequenceAligner()

    print("[eval] Tier 0: synthetic perturbations over representative real references ...")
    run_tier0(aligner, reference_library, run_metrics, notes)

    if manifest_path.exists():
        manifest = load_manifest(manifest_path)
    else:
        manifest = {}
        notes.append(f"tier1: manifest not found at {manifest_path}")

    if not performance_dir.is_dir():
        notes.append(f"tier1/tier2: performance dir not found: {performance_dir}")
        boundaries_by_file, practice_notes_by_file = {}, {}
        run_metrics["coarse.wall_clock_s"] = 0.0
    else:
        print(f"[eval] Tier 1: manifest identification + coverage against {performance_dir} ...")
        coarse_time_acc = [0.0]
        boundaries_by_file, practice_notes_by_file = run_tier1(
            aligner, reference_library, performance_dir, manifest, run_metrics, notes, coarse_time_acc
        )
        run_metrics["coarse.wall_clock_s"] = coarse_time_acc[0]

        print("[eval] Tier 2: prelude7 fixed-vs-broken differential ...")
        run_tier2(aligner, reference_library, boundaries_by_file, practice_notes_by_file, run_metrics, notes)

    scorecard = Scorecard(
        label=f"alignment_eval@{dt.datetime.now().isoformat(timespec='seconds')}",
        metrics=run_metrics,
        meta={"notes": notes, "reference_count": len(reference_library)},
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    scorecard.to_json(out_path)
    print(f"[eval] wrote scorecard ({len(run_metrics)} metrics) to {out_path}")

    for note in notes:
        print(f"[note] {note}")

    if args.baseline:
        baseline = Scorecard.from_json(Path(args.baseline))
        deltas = diff_scorecards(baseline, scorecard)
        print()
        print(f"[eval] diff vs. baseline {args.baseline}:")
        _print_diff_table(deltas)
        if has_regression(deltas):
            print("\n[eval] REGRESSION DETECTED")
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())

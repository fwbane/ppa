# Alignment eval — handoff to Sonnet

The **correctness-critical core is done and tested** (14 Tier-0 tests, all
green via `uv run --extra dev python -m pytest tests/test_alignment_eval.py`).
Treat the three modules below as a frozen, trustworthy API and build the
plumbing on top. Do **not** redefine metrics or ground truth — reuse them.

## What already exists (do not reimplement)

- `alignment_eval/perturbations.py` — synthetic performances with ground
  truth known by construction. `GroundTruth(label, practice_notes,
  expected_pairs, expected_unmatched_ref, meta)`. Builders: `identity`,
  `tempo_scale(factor)`, `drop_passage(start_frac,end_frac)`,
  `inject_wrong_notes(count,seed)`, `roll_chords(spread_ms)`,
  `compress_time_range(start_frac,end_frac,target_gap_ms)` (fast-run/trill).
- `alignment_eval/metrics.py` — `pairing_scores`, `pairing_recall_in_ref_range`,
  `reference_coverage`, `monotonicity`, `identification_scores`,
  `repeat_evidence`. Signatures documented in-module.
- `alignment_eval/scorecard.py` — `Scorecard(label, metrics, meta)` with
  `to_json`/`from_json`; `diff_scorecards(baseline, current)` →
  `list[MetricDelta]` (regressions first); `has_regression`; `metric_direction`
  (leaf-based; already knows higher/lower-is-better). **Namespace metric keys**
  so directions inherit, e.g. `tier1.20241004_scales.identification.precision`.
- `alignment_eval/probes/` — **not part of this harness**, and not something to
  wire into it. One-off diagnostics that answer a specific design question
  against real persisted data and keep the answer re-runnable. See
  `probes/README.md`. Relevant to Tier 1 only as a warning: the existing probes
  label ground truth from `mapped_ref_note_index`, which is circular, and their
  READMEs point at `perturbations.roll_chords` / `compress_time_range` as the
  non-circular replacement — those two builders are the right ground truth for
  any chord-grouping question the manifest ends up covering.

## Loading real data (offline, no server)

```python
from app.services.midi_processor import MidiProcessor
from app.alignment.base import ReferencePiece
from app.alignment.dtw_aligner import DTWSequenceAligner

notes = MidiProcessor(str(path)).extract_notes()          # list[NoteEvent], onsets in ms
aligner = DTWSequenceAligner()
boundaries = aligner.coarse_align(practice_notes=..., reference_library=[ReferencePiece(...)])
pairs = aligner.fine_align(practice_segment=..., reference_notes=..., reference_title=...)
```

Reference id convention: use the filename stem (e.g. `bach_wtc2_Prelude7`) so
manifests can name references by their obvious name. Titles drive the
scale/arp threshold overrides, so pass the stem as `title` too.

## Build these

### 1. `backend/scripts/eval_alignment.py` (CLI)
- It runs as `python scripts/eval_alignment.py ...`, so `sys.path[0]` is
  `scripts/` — insert the backend root first:
  `sys.path.insert(0, str(Path(__file__).resolve().parents[1]))` then import
  `alignment_eval` and `app`. (Or run via `uv run python -m ...`.)
- Flags: `--references-dir` (default `../data/reference`),
  `--performance-dir` (default `../data/performance`), `--manifest`,
  `--out scorecard.json`, `--baseline old.json`.
- Load the reference library once. Run all three tiers. Emit one `Scorecard`
  to `--out`. If `--baseline` given, print the `diff_scorecards` table
  (`key | baseline | current | Δ | status`, regressions first) and exit
  non-zero if `has_regression`.
- Time the coarse stage and record `coarse.wall_clock_s` (this doubles as the
  seed-prefilter before/after benchmark the coarse doc asks for).

### 2. Tier 0 in the scorecard
For each perturbation, over a few representative real references, run
`fine_align` and record `tier0.<perturbation>.{recall,precision,false_match_rate}`.
For `compress_time_range`, also record
`tier0.compress.tail_recall = pairing_recall_in_ref_range(pairs, truth, ref, truth.meta["after_ref_indices"])`
— the tracked (soft) trill-tail-drop number. **Do not hard-fail on tail_recall**;
it is expected low on current code and should climb when the semi-global
`fine_align` fix lands (see `trill_alignment_investigation.md`).

### 3. `backend/alignment_eval/manifest.yaml` (Tier 1) + loader
Author from the facts the user gave:
```yaml
20241004_scales.mid:               # all 13 scale-named refs (12 keys; C has two files)
  contains: [A_major_scale_01, Ab_major_scale_01, B_major_scale_01, Bb_major_scale_01,
             C_major_scale, C_major_scale_01, D_major_scale_01, Db_major_scale_01,
             E_major_scale_01, Eb_major_scale_01, F_major_scale_01, G_major_scale_01,
             Gb_major_scale_01]
  ordered: true
  # NOTE: C_major_scale.mid and C_major_scale_01.mid are near-duplicates. Expect
  # the aligner to match one (or both) for the single played C scale — score
  # identification leniently for this pair (don't count the second C as a false
  # positive), and treat it as a real probe of scale false-positive risk.
20251203_wtc2_prelude7.mid:
  contains: [bach_wtc2_Prelude7]
  has_repeat: true                 # restart at ~90–120 s
20251203_wtc2_prelude7_fixed.mid:
  contains: [bach_wtc2_Prelude7]
```
Per file: `coarse_align` against the full library, then
`identification_scores(found_ids, contains)`. For each expected reference,
run `fine_align` on its matched segment and record `reference_coverage` and
`monotonicity`. If `ordered`, check matched segments appear in listed order.
Record under `tier1.<file>.*`.

### 4. Tier 2 differential (no labels)
Using the prelude7 pair, assert and record:
- `tier2.prelude7.coverage_fixed_ge_broken` (1.0/0.0)
- `tier2.prelude7.repeat_detected_in_broken` = `repeat_evidence(...) >= 2`
Broken should show the repeat; fixed should not; fixed coverage ≥ broken.

### 5. pytest wrapper (optional)
A `tests/test_alignment_eval_realdata.py` that skips if data dirs are absent,
runs Tier 1/2, and asserts the *hard* invariants only (identification recall
== 1.0 for the scales/prelude, repeat detected in broken). Tier-0 hard
assertions already live in `tests/test_alignment_eval.py`.

## Open items to confirm with the user before finalizing the manifest
- Exact scale reference list for `20241004_scales.mid` (all 24? both hands?
  arps too?).
- Nothing else blocks — the restart location (~90–120 s) is only needed as a
  sanity note; Tier 2 detects the repeat structurally, not by timestamp.

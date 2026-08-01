# Probes

One-off diagnostic scripts that answer a **specific** design question with measurements, then stay
around so the answer can be re-checked instead of re-argued.

Probes are not part of the regression harness. The harness (`runner.py`, `manifest.yaml`,
`scorecard.py`) tracks metrics over time against synthetic ground truth; a probe interrogates real
persisted data to decide whether some proposed change is worth building at all. Probes may reach into
private helpers and read `backend.db` directly — that is fine here and would not be fine in the
harness.

All probes read `backend/backend.db` and `data/reference/` by default and take `--db` /
`--reference-dir` / `--reference-title` overrides. Run them from `backend/`:

```bash
uv run --extra dev python alignment_eval/probes/<probe>.py
```

## `chord_grouping_signals_probe.py`

Asks: **which signal separates a genuine chord from fast sequential notes?** Measures three
candidates — reference-side duration overlap (whole library), performance-side duration overlap, and
an `max_adjacent_gap_ms` sweep — plus the multi-note share of chord-events on each side, which is the
one statistic here with no dependency on any alignment.

Verdict as of 2026-07-30: none of them work. Duration overlap tracks polyphony rather than
simultaneity, and grouping precision is flat at 25–33% across a 4.7× range of gap thresholds. Details
in `trill_alignment_investigation.md`, section "Measured results".

## `ref_conditioned_grouping_probe.py`

Asks: **would reference-conditioned grouping (option 1 of the trill investigation) pay for its
two-pass architecture?** Runs baseline grouping, the real bootstrap two-pass, and an *oracle* variant
whose cardinality comes from the persisted alignment, all through the production
`glocal_align` → `interpolate_time_map` → `assign_notes_for_chord_pair` path. The oracle bounds what a
perfect pass 1 could ever deliver, so a flat oracle kills the direction regardless of pass-1 quality.

Verdict as of 2026-07-30: it fixes over-grouping (58% → 9% multi-note, matching the reference's 11%)
and raises mean chord similarity (0.69 → 0.87), but recovers ~4% *fewer* correct notes, oracle
included. `note_assignment.py` re-derives pairs from raw note times independently of grouping, so
grouping is decoupled from note accuracy by design.

## `reference_midi_artifacts_probe.py`

Asks: **does the reference MIDI contain phantom notes, and do they distort the option-1 comparison?**
A tie in the score is often rendered as two note events, the second starting the instant the first
ends; if so, no performance ever strikes it. MIDI cannot distinguish that from a genuinely repeated
note, so the probe uses the *performances as arbiter* — comparing how often each event of the pair gets
attacked. An absolute "never attacked" rule under-detects (a phantom still picks up spurious pairs);
the ratio between the two events is the working test.

Verdict as of 2026-07-30: 740 zero-gap adjacencies library-wide (3.1% of notes) but only 14 are
suspected artifacts once arbitrated. They explain none of the option-1 −4%, because Prelude 10 has zero.
The probe's second half found the actual cause: 85% of that loss sits in pairs where another same-pitch
reference note is within ±300ms, i.e. baseline collecting credit for pairing the wrong instance. On
unambiguous pairs the gap is −1.0%.

## `blended_timing_probe.py`

Not an analysis against real data — a **viewer** for the synthetic scenarios in
`timing_error_blend_plan.md`. `test_timing_error_blend.py` proves the candidate
blend (`alignment_eval.blended_timing`) matches its hand-derived formulas, but
a green pytest run only shows pass/fail; this probe rebuilds the same fixtures
and prints the actual measure-anchored vs. blended values per note so they can
be read directly. Takes `--w` (default `0.25 0.5 0.75`) to print multiple
blend weights side by side.

```bash
uv run --extra dev python alignment_eval/probes/blended_timing_probe.py --w 0.5
```

## `export_grouping_view.py` + `grouping_view_template.html`

Not an analysis — a **viewer**. Emits a standalone HTML page showing reference notes as hollow outlines
at their mapped performance time, played notes as solid bars on the same pitch grid, and two ribbon
lanes comparing how baseline and reference-conditioned grouping carve those notes into chord-events.
Windows are auto-selected where the two disagree most; suspected tie artifacts are marked.

```bash
uv run --extra dev python alignment_eval/probes/export_grouping_view.py --out /tmp/grouping_view.html
```

Reference durations are scaled by a single segment-wide tempo ratio, so outline lengths are indicative
rather than exact.

## Ground-truth caveat

Both probes label groups using `performance_notes.mapped_ref_note_index`, which comes from an
alignment that itself used today's grouping — the labels are biased *toward* agreeing with current
behaviour, so measured precision is an upper bound. For a stricter rerun, build the same comparison on
`alignment_eval/perturbations.py`, whose `roll_chords(spread_ms)` and `compress_time_range(...)`
generate exactly the rolled-chord vs fast-run contrast with ground truth known by construction.

## Adding a probe

Keep the question in the module docstring, state the verdict and its date in this README, and record
the numbers in whichever design doc the question came from. A probe whose conclusion lives only in a
terminal scrollback has failed at its job.

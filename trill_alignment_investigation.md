# Trill/fast-run misalignment: investigation notes

**Status:** root-caused. Option 2 has since landed. Duration overlap (a new candidate) is measured and rejected. Option 1 is measured and **roughly neutral, not harmful** — its apparent −4% cost turned out to be mostly a defect in the comparison metric. See "Measured results (2026-07-30)" at the bottom, and especially section 6, which supersede the "Candidate fix directions" ranking above. Read those before acting on anything here.

This document exists so the investigation isn't lost between sessions — pick up here rather than re-deriving it.

## Summary

Two symptoms that looked separate turned out to be the same root cause:

1. "Trills throw off alignment" (general observation across practices).
2. A specific manually-added segment's aligned notes stopped ~35 seconds before the segment's actual end, even though both the reference and the performance had plenty of unmatched material left (see reproduction below).

**Root cause:** `group_performance_chords` (`backend/app/alignment/chord_grouping.py`) decides whether nearby notes form one "chord" using only timing (adjacent-onset gap + pitch distinctness + span cap). A fast alternating two-note figure (rapid trill/tremolo-like passage) satisfies that heuristic just as well as a genuine rolled chord does — there's no timing-only signal that tells them apart. When the performance-side grouper merges an alternating run into paired chords while the reference has the same passage as a sequence of single notes, the chord-set Jaccard distance between them is at or near maximum for the whole passage (e.g. reference `{62}` vs. performance-grouped `{60,76}` share zero pitches). That drags the cumulative alignment score down hard.

Because `fine_align` (`backend/app/alignment/dtw_aligner.py`) uses **local** (Smith–Waterman) alignment, once a bad patch has dragged the running score below the best peak seen so far, the algorithm never has a reason to climb back through it — the optimal local alignment just ends at the pre-bad-patch peak. Everything after the trill, even perfectly good matching material, is silently dropped from the match rather than being explained (however imperfectly) by the alignment.

## Reproduction

Practice `20260704_practice.mid` (practice_id `ed126fa6-38f2-4702-99b2-e72ddd6b38fc`), manually-added segment `d6552cf2-c591-4dee-b944-c71dcfea59c9` against reference `bach_wtc1_Prelude10` (reference_id `46aa7e2b-52b7-4ecc-b475-989ab55e9362`), segment window 574160–710670 ms.

```
reference_chords: 1059 total   practice_chords: 670 total (within the segment window)
match.query_range  = (0, 587)   # reference: stops at 104.1s of the piece's own timeline (1059 chords span 0-140.2s)
match.series_range = (0, 428)   # practice: stops at 674.58s -- matches the user-observed cutoff exactly
```

471 reference chords and 241 practice chords past the cutoff were never even considered.

Chord content right at the cutoff (`chord_grouping.py` output):

```
reference chords 587-599 (single notes, alternating):
  62, 77, 60, 76, 62, 77, 60, 76, 59, 74, 57, 72, 59, ...

practice chords 428-441 (grouped into pairs by the timing heuristic):
  [62], [60,76], [62,77], [60,76], [59,74], [57,72], [59,68], [60,69], ...
```

The reference plays the same two pitches as *separate sequential notes*; the performance grouper merges each pair into one chord because they land within the adjacent-gap window. Jaccard distance between `{62}` and `{60,76}` is 1.0 (no shared pitches) — a maximally bad "match" for the whole passage.

## Why this is genuinely hard (not a threshold tweak)

The original design deliberately gives `group_performance_chords` a generous span (up to 350ms) so a *slowly, dramatically rolled* chord still collapses into one chord-event instead of registering as several separate single-note events that a 1:1 chord-sequence alignment can't easily reconcile against one multi-note reference chord. That's the same timing signature a fast alternating run produces. **Timing alone cannot disambiguate "rolled chord" from "fast alternation"** — both are "a handful of distinct pitches close together in time." Tightening the grouping window would fix the trill case and break genuine rolled-chord handling; loosening it makes trills worse. This is a real tension in the current design, not a bug in the usual sense.

## Candidate fix directions

Roughly in order of how promising they seem, not commitment order:

1. **Reference-conditioned performance grouping (your idea, and currently the leading candidate).** Once a coarse time correspondence exists between a practice segment and its reference (which `fine_align` already computes via the chord-to-chord alignment / `interpolate_time_map`), the reference's own chord cardinality at each mapped position is known ground truth: if the reference is a run of single notes there, the performance shouldn't be grouped into chords in that region regardless of timing; if the reference has a real multi-note chord there, the current generous grouping is appropriate. This implies a two-pass structure:
   - Pass 1 (bootstrap): coarse time correspondence using today's grouping (accepting it may be locally wrong exactly in trill regions, same as now).
   - Pass 2 (refine): re-group performance notes per-region using the reference's expected chord size near the mapped time for that region, then re-run (or locally patch) the alignment with corrected grouping.
   This is more invasive (a real architectural addition, not a parameter change) but directly targets the actual ambiguity instead of guessing at better timing thresholds.

2. **Make `fine_align` semi-global instead of fully local, within a segment.** Since segment boundaries are already trusted (user-selected or coarse-detected), it's reasonable for fine-grained alignment to be biased toward explaining the *whole* selected span — tolerating a bad patch as an expensive-but-bounded gap — rather than truncating everything after the first patch that drags the score down. This wouldn't fix the underlying trill mis-scoring, but it would stop losing legitimate material after a rough passage, independent of whatever grouping fix eventually lands. Cheaper to try, and likely worth doing regardless of (1).

3. **Move the "chord" concept out of grouping and into the cost function.** Don't pre-group performance notes into chords for the sequence-alignment stage at all; align individual notes with a cost function that gives partial credit for "notes within N ms of each other, order-agnostic" without ever committing to a hard chord boundary. Removes the grouping-ambiguity problem entirely but is a bigger redesign of `chord_alignment.py`'s cost model.

Options 1 and 2 are not mutually exclusive — (2) is a small, mostly-orthogonal improvement worth doing regardless of which longer-term direction (1) or (3) gets picked for the grouping problem itself.

## Relevant code

- `backend/app/alignment/chord_grouping.py` — `group_reference_chords`, `group_performance_chords`
- `backend/app/alignment/chord_alignment.py` — `local_align` (Smith–Waterman/Gotoh core), `interpolate_time_map`
- `backend/app/alignment/dtw_aligner.py` — `DTWSequenceAligner.fine_align` (where the locality tradeoff lives)

---

# Measured results (2026-07-30)

Everything above this line was reasoning from a single repro. Everything below is measured against
all 12 persisted segments of `bach_wtc1_Prelude10` (plus, where noted, all 62 references). This
section supersedes the "Candidate fix directions" ranking.

Reproduce with:

```bash
uv run --extra dev python alignment_eval/probes/chord_grouping_signals_probe.py
uv run --extra dev python alignment_eval/probes/ref_conditioned_grouping_probe.py
```

Note the original repro (practice `ed126fa6…`, segment `d6552cf2…`, reference `46aa7e2b…`) is **gone
from `backend/backend.db`** — the DB has been rebuilt since, and `20260704_practice.mid` is no longer
in `data/performance/`. Prelude 10 is now `b97489ce-8d81-430b-8774-1bd1e8088791`. The 12 surviving
segments of the same reference were used instead, which is strictly better evidence than one repro.

## 0. Option 2 already landed

`fine_align` no longer uses `local_align`. It calls `glocal_align` (`chord_alignment.py:164`), which
forces the reference to be spanned start-to-end so a bad patch costs a bounded affine gap instead of
letting the DP truncate. See `alignment_eval/SEMIGLOBAL_SPEC.md`. The "35 seconds silently dropped"
symptom is therefore addressed, and any statement above that `fine_align` is Smith–Waterman is stale.

## 1. Duration/offset overlap — REJECTED

New candidate, not in the original list: group notes into a chord only if they *sound together*, not
merely *start together*. A rolled chord is held (first note still sounding when the last arrives); a
trill releases each note as the next begins. Scale-free form used throughout, since an absolute ms
threshold breaks on staccato chords and on legato trills:

```
gap_ratio = (last.onset - anchor.onset) / anchor.duration
```

**Reference side: there is nothing to fix.** Across all 62 references —

```
group_reference_chords   : 5354 multi-note chords, 0 sequential-looking (gap_ratio > 0.5)
build_reference_clusters : 5242 clusters,          0 sequential-looking
```

Not one group in the entire library. The tight 15ms/30ms onset windows already suppress the ornament
case completely, so adding a duration check to `metrics.py:build_reference_clusters` would be dead
code. The concern its docstring raises is sound in principle but is not realized by this library.

**Performance side: the signal does not separate the classes.** Ground truth: two notes in one group
whose `mapped_ref_note_index` values are >30ms apart in the reference are sequential material. Over
885 genuine and 2644 false groups —

|                | median gap_ratio | p95   | median anchor overlap |
|----------------|------------------|-------|-----------------------|
| GENUINE chords | 0.054            | 0.410 | +298 ms               |
| FALSE chords   | 0.078            | 0.373 | +169 ms               |

The distributions coincide. At `gap_ratio > 0.5` you split 102 false groups (3.9% of them) and 28
genuine ones; no threshold in 0.3–1.0 does useful work.

**Why the idea fails.** It assumes a single voice releasing each note before the next. Real playing
does the opposite: median note duration 172ms against a median IOI of 115ms, so notes routinely
outlive the following onset. And in two-voice texture the sustained voice *genuinely* overlaps the
moving one:

```
perf pitch=71 onset=632354.7 dur=620.8  | ref#323 pitch=71 onset=46986
perf pitch=57 onset=632387.0 dur= 63.0  | ref#324 pitch=57 onset=47222
```

Anchor still held 589ms when the second note starts, yet the reference has them 236ms apart on
different beats. **Key overlap measures polyphony, not simultaneity.** Pedal handling would not
rescue it — CC64 is unparsed today (`midi_processor.py:76-80` derives duration from `note_off`
alone), but extending notes to pedal release would only *increase* overlap on both classes.

## 2. The adjacent-gap threshold is not mistuned

Alignment-independent framing: both sides describe the same music, so their multi-note shares should
roughly agree. Reference is **11.1%** multi-note (118/1059). Performance at the 70ms default is
**50.9%** — over-grouping by ~5×. But tightening does not fix it:

```
 gap_ms   multi groups   genuine   false   precision   multi% of events
     70           4794       885    2644       25.1%             50.9%
     40           4345       843    2347       26.4%             43.2%
     25           3627       747    1903       28.2%             33.2%
     15           2589       609    1236       33.0%             21.2%
```

Precision stays flat at 25–33% across a 4.7× range. A flat curve over that span is the signature of
a feature that does not separate the classes — the same verdict as duration, reached independently.

## 3. Option 1 (reference-conditioned grouping) — measured at its ceiling, NO GAIN

Tested without building the two-pass architecture, via
`alignment_eval/probes/ref_conditioned_grouping_probe.py`. Four strategies run through the real
`glocal_align` → `interpolate_time_map` → `assign_notes_for_chord_pair` path:

- `boot+cap` / `boot-gate` — the actual proposal: group with today's rules, take the chord-level time
  map from that alignment, re-group conditioned on the reference's chord cardinality at each mapped
  position, re-align. `+cap` also caps group size at the expected cardinality; `-gate` only blocks
  grouping where the reference expects a single note.
- `oracle+cap` / `oracle-gate` — cardinality taken from the persisted alignment's
  `mapped_ref_note_index` instead of a bootstrap map. Not implementable in production; it bounds what
  a *perfect* pass 1 could ever deliver.

Headline metric is correct-pitch note pairs recovered (a pair whose performance pitch equals its
reference pitch is a real recovered note, needing no labelling).

```
total correct-pitch note pairs, baseline       11765
total correct-pitch note pairs, boot+cap       11267   -498  (-4.2%)
total correct-pitch note pairs, boot-gate      11198   -567  (-4.8%)
total correct-pitch note pairs, oracle+cap     11246   -519  (-4.4%)
total correct-pitch note pairs, oracle-gate    11198   -567  (-4.8%)
```

**The grouping fix works exactly as designed and it does not help.** Per-take, over-grouping collapses
from ~58% to ~9% (against the reference's 11.1%) and mean chord similarity rises hard:

```
take                       strategy      events  multi%  meanSim  residMs  notePairs  correct  vs base
20250301_practice.mid@908  baseline         745   60.4%    0.726     21.0       1182     1128       --
                           boot+cap        1145    9.2%    0.832     10.3       1158     1046      -82
                           oracle+cap      1130   10.5%    0.834     10.6       1153     1044      -84
20250609_practice.mid@816  baseline         695   60.9%    0.741     18.5       1148     1110       --
                           boot+cap        1056   10.2%    0.844      8.7       1129     1029      -81
```

Two hypotheses for the regression were tested and refuted: it is not the size cap (all four variants
land in a tight −4.2% to −4.8% band) and it is not a degraded time map (the timing residual *halves*,
~21ms → ~10ms, in every take). Caveat: `residMs` is computed only over pairs that survived, so it is
conditioned on the output and is not clean evidence about map accuracy in isolation.

**The mechanism was subsequently found — see section 6. Most of the −4% is a defect in the metric,
not in the grouping. The real cost is closer to −1%.**

The structural reason none of this moves note recovery is documented in `note_assignment.py`'s module
docstring: note-level pairing is re-derived from raw note times and pitches within ±200ms of the
mapped chord time, *deliberately independent of which performance group a note fell into*, so "an
upstream grouping mistake cannot corrupt the final pairing." Grouping only feeds the time map, and the
time map is already accurate enough. **Grouping quality is decoupled from output quality by design.**
The 5× over-grouping is alarming to look at and functionally almost inert.

## 4. Where over-grouping does still cost something

Not note recovery — the **acceptance gate**. `fine_align` rejects a match when mean similarity over
matched chords falls below `fine_min_average_score` (0.6, `dtw_aligner.py:70`). Baseline sits at
0.690–0.741 on the heavily over-grouped takes: only ~0.09–0.14 of headroom before a legitimate segment
is thrown away entirely. Reference-conditioned grouping lifts that to 0.83–0.88 (~0.23–0.28 of
headroom). Same argument applies to `_score_to_confidence` and to `coarse_min_reference_coverage`.

So option 1 is a **robustness** change for segment acceptance and confidence scoring, not a
note-accuracy change. Whether that is worth a two-pass architecture depends on whether segments are
actually being rejected at the gate in practice — which nobody has measured yet, and which is much
cheaper to measure than to build.

## 5. Revised recommendations

1. **Do not add duration/overlap logic anywhere.** Measured dead on the reference side, measured
   useless on the performance side, and not repairable by pedal handling.
2. **Do not retune `performance_chord_adjacent_gap_ms`.** Flat precision across 15–70ms.
3. **Option 1's note-accuracy objection is mostly a measurement artifact** (section 6). Its real cost
   is ~−1.0%, within noise of neutral, and it improves chord similarity, timing residual, and
   monotonicity. The decision should rest on the acceptance-gate benefit, not on the −4.2% headline.
4. **Measure the acceptance gate first.** Count how often real segments land within ~0.1 of
   `fine_min_average_score`, or are rejected outright. That single number decides whether option 1 has
   any value left; it is a query, not an architecture.
5. **If the loop is reopened, use non-circular ground truth.** All labels here derive from an
   alignment that itself used today's grouping, biasing precision *upward*
   (real over-grouping is likely worse than 75%). `alignment_eval/perturbations.py` already provides
   `roll_chords(spread_ms)` and `compress_time_range(...)` with ground truth known by construction —
   exactly the rolled-chord vs fast-run pair this whole question turns on.
6. **Stop using bare correct-pitch-pair counts to compare alignment changes** (section 6). Report the
   instance-unambiguous subset alongside the total, or the metric will reward whichever variant has the
   sloppier time map.
7. **Sweep the reference library for tie artifacts as its own task**, unrelated to grouping. 14 are
   confirmed across 6 references and each one is a permanent phantom "missed note" in the user-facing
   stats for that piece.

---

# 6. Where the −4% actually comes from (2026-07-30, later)

Prompted by the observation that a `D#5` in `bach_wtc2_Prelude7` at 17.23s is tied in the score and so
should not sound anew — i.e. that the reference MIDI itself may contain phantom notes that inflate or
deflate any comparison built on it. Confirmed, and it opened a bigger problem with the metric.

Probe: `alignment_eval/probes/reference_midi_artifacts_probe.py`.
Visual: `alignment_eval/probes/export_grouping_view.py` (piano-roll comparison of both groupings).

## 6a. The reported tie artifact is real

```
pitch 75 (D#5): onset=15957.5 dur=1276.6 end=17234.0   (ref#118)
                onset=17234.0 dur= 638.3 end=17872.3   (ref#132)   gap = -0.0ms
```

Using the **performances as arbiter** across all 15 Prelude 7 takes:

```
ref#118 (the note it would tie from) attacked in 15/15 takes
ref#132 (the suspected phantom)      attacked in  2/15 takes
```

That asymmetry is the signature of a tie written as two note events. Note the detector matters: an
absolute "attacked in zero takes" rule **misses** this case, because a phantom still collects the
occasional spurious pairing from its held neighbour. The working test is the *ratio* of attacks
between the two events of the adjacency (flag at ≤ 0.30 with the first event seen 3+ times).

## 6b. Library-wide, ties are real but rare

Zero-gap same-pitch adjacency is ambiguous in MIDI — a tie and a genuinely repeated note render
identically — so the candidate population is large: **740 candidates, 3.1% of 23979 notes**, heavily
concentrated in `beethoven_op34_theme` (17.0%), `beethoven_op34_var4` (14.7%), `bach_wtc2_Prelude1`
(8.1%). But once the performances arbitrate, almost all are genuine repeated notes:

| reference | candidates | suspected tie artifacts |
|---|---|---|
| bach_wtc2_Prelude7 | 25 | 6 |
| beethoven_op34_theme | 60 | 3 |
| beethoven_op34_var6 | 100 | 2 |
| bach_wtc2_Prelude1 | 67 | 2 |
| beethoven_op34_var4 | 63 | 1 |
| **bach_wtc1_Prelude10** | **4** | **0** |

The detector is biased toward *under*-counting: a phantom that the aligner reliably pairs to a
neighbouring same-pitch note looks "genuinely re-articulated". Treat 14 as a floor.

**So tie artifacts cannot explain the −4%.** It was measured entirely on Prelude 10, which has 4
adjacency candidates in 1232 notes and zero flagged. Phantom-involved pairs: 0 for both strategies.

## 6c. But the −4% *is* mostly a metric artifact — a different one

`correct-pitch pair` credits any pair whose performance pitch equals its reference pitch. Where two
same-pitch reference notes sit close together, a **looser time map can pair the wrong instance and
still collect the credit**. Baseline's map is looser (residual ~21ms vs ~10ms), so it harvests more of
this. Splitting the delta by whether another same-pitch reference note lies within ±300ms:

```
correct-pitch pairs                baseline    11765   refcond    11267      -498 (-4.2%)
  of which instance-unambiguous    baseline     7663   refcond     7589        -74 (-1.0%)
  of which instance-ambiguous      baseline     4102   refcond     3678       -424 (-10.3%)
  of which phantom (0-take) refs   baseline        0   refcond        0         +0 (+0.0%)
mean reference coverage            baseline    0.862   refcond    0.854
monotonicity violations            baseline        2   refcond        1
```

**85% of the loss (424 of 498) sits in instance-ambiguous pairs.** On the pairs where the metric cannot
be gamed, the gap is −1.0% — within noise. Meanwhile refcond wins on chord similarity (0.69 → 0.87),
timing residual (~21ms → ~10ms) and monotonicity (2 → 1), and is level on reference coverage.

The original conclusion "option 1 costs 4% of recovered notes" does not survive. The honest statement
is that **option 1 is roughly neutral on note accuracy and positive on every timing-quality signal
measured**, so the case for or against it rests entirely on the acceptance-gate argument in section 4.

The user's instinct that the −4% "may represent or partially capture error in the ground truth" was
directionally right, and pointed at the right kind of problem — reference-MIDI duplicate pitches
corrupting the measurement. The mechanism turned out to be repeated-pitch instance ambiguity in
general rather than tie artifacts specifically.

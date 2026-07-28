# Semi-global `fine_align` — implementation spec

**Status:** spec ready; implement *after* a baseline scorecard exists.
**Owner:** Opus (the DP change is the risky core). Tests/gating can be Sonnet.
**Fixes:** the tail-drop from `trill_alignment_investigation.md` (candidate fix #2).

## The problem, stated as an algorithm property

`fine_align` calls `chord_alignment.local_align` — a fully *local*
(Smith–Waterman/Gotoh) alignment. Local alignment has two properties that
combine into the bug:

1. **Free ends** (good — a segment may cover only part of a reference).
2. **Zero-clamped interior** (`H[i][j] = max(0, …)` and traceback stops at
   `h[i][j] <= 0`). This lets the path *restart* anywhere.

When a segment is `head … BAD PATCH … tail`, the BAD PATCH (a trill/fast-run
mis-grouped into chords with ~maximal Jaccard distance) drives the running
score down. Because of property 2, the single best path is whichever of
`{head, tail, head+patch+tail}` scores highest — and a sufficiently bad patch
makes `head` alone win, so the entire `tail` is silently dropped even though
it is legitimate matching material inside a **trusted** segment window.

## The fix, stated as the property we want

Within a trusted segment we want **free ends but a connected interior**: once
the alignment has committed to a start and an end anchor, the material between
them must be *explained* — a bad interior patch becomes a bounded affine
**gap**, never a truncation point. This is the classic *glocal / fitting*
alignment shape, not full Needleman–Wunsch (we still do NOT force consuming
the whole reference — free ends stay).

Precisely:

> The reported alignment must span from its first matched anchor to its last
> matched anchor with no interior reset; ends outside those anchors are free.

## Two candidate implementations

Both are viable; I'll pick during implementation based on which keeps the
verified-correct textbook structure of `chord_alignment.py` most intact.

### Option A — anchor-and-connect (reuses existing machinery)
We already have `top_k_matches` (masking-based extraction of multiple
non-overlapping local matches). For a segment:
1. Take the highest-scoring local match as the primary anchor block.
2. If additional high-scoring blocks exist *after* it within the segment
   (same reference, disjoint series range), stitch them to the primary block
   by an affine-gap connector through the interior region, rather than
   returning only the single best block.
3. The stitched path's pairs feed `interpolate_time_map` exactly as today.

Pro: minimal change to the DP; the connector cost is affine-gap-consistent.
Con: "when to stitch vs. treat as a separate take" needs a rule that doesn't
re-break the legitimate repeat/restart case (which *should* stay separate).

### Option B — glocal recurrence (one matrix, changed endpoints)
Modify `local_align` (or add `glocal_align` beside it) so that:
- The interior `H` is **not** clamped to 0 (remove the `best = 0.0` floor in
  the main recurrence); only the *start* is free.
- Free start: first column/row of `H` initialized to 0 (start gaps free).
- Free end: pick the best cell in the **last query row** *or* last series
  column region (fitting alignment), not the global max.
- Traceback runs until the free-start boundary instead of stopping at
  `h<=0`.

Pro: one clean matrix, textbook "fitting alignment"; interior is provably
connected. Con: bigger edit to the verified core; must keep affine-gap E/F
recurrences correct under the removed floor.

**Leaning:** Option B is the more honest fix (it changes the actual property
rather than post-hoc stitching), and the fitting-alignment recurrence is
textbook. I'll prototype B; fall back to A if B destabilizes the clean cases.

## Invariants the change MUST preserve (these are the gates)

Measured by the eval harness scorecard; acceptance = tail_recall up, nothing
else regressed (`diff_scorecards` → no `regressed` rows):

1. **Clean cases unchanged.** `tier0.identity.recall == 1.0`,
   `tier0.drop_passage.recall == 1.0`, `tier0.inject_wrong_notes.recall == 1.0`
   with `false_match_rate == 0.0`, `roll_chords`/`tempo_scale` recall ≥ today.
2. **The target metric improves.** `tier0.compress.tail_recall` rises
   materially (today: expected low; after: near the pre-patch level).
3. **No over-extension.** The opposite failure — gluing across a region that
   should NOT match and fabricating pairs — must NOT appear:
   - `tier0.*.false_match_rate` does not rise,
   - `tier0.*.precision` does not fall,
   - `tier1.*.monotonicity.violation_rate` does not rise,
   - `tier1.*.identification.precision` does not fall (no new spurious
     whole-reference matches, esp. scales/arps).
4. **Repeats still separate.** `tier2.prelude7.repeat_detected_in_broken`
   stays true — the fix must not merge two genuine takes into one glocal blob.
   (This is the main risk for Option A; a guard for Option B too.)

## Why the blast radius is bounded (reassurance, not an excuse to skip gates)

Even if the chord-level path is extended through a bad patch, the downstream
`note_assignment.assign_notes_for_chord_pair` still does windowed Hungarian
with **reject slots** — genuinely unmatchable notes in the bad region are left
unpaired rather than force-matched. So "connected interior" at the chord level
does not automatically fabricate bad note pairs; invariant #3 verifies this
held rather than assuming it.

## Scope guardrails

- **Segment-scoped only.** This change applies to `fine_align` (trusted
  segment). `coarse_align` stays fully local — it is *supposed* to find and
  truncate to strong local regions across the whole practice. Do NOT make
  coarse glocal.
- Keep `local_align` intact for coarse; if Option B, add `glocal_align`
  alongside rather than repurposing the coarse path.
- This is fix #2 only. Reference-conditioned regrouping (fix #1) remains a
  separate, later, orthogonal effort; #2 is expected to help regardless.

## Implementation order

1. Baseline scorecard captured on current HEAD (prerequisite — provides the
   before-numbers every gate compares against).
2. Implement the recurrence/endpoint change (Option B prototype).
3. Run `tests/test_alignment_eval.py` (Tier-0 hard tests) + the eval CLI with
   `--baseline baseline.json`; require no `regressed` rows and tail_recall up.
4. Flip `tail_recall` from tracked-soft to a hard assertion once green.
5. Confirm on real data via Tier 2 (prelude7 fixed-vs-broken coverage).

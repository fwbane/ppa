"""Offline alignment-quality evaluation harness.

Three tiers of "labels", all near-zero manual cost:

- Tier 0 (``perturbations``): synthetic performances built from a reference,
  whose correct alignment is known *by construction* -- exact ground truth
  with no annotation. Encodes each failure mode from
  ``trill_alignment_investigation.md`` and ``coarse_align_seed_prefilter_plan.md``.
- Tier 1 (silver): real performances + a one-line-per-file manifest naming
  which references each contains. Metrics computed against that manifest.
- Tier 2 (differential): fixed-vs-broken pairs -- relative assertions that
  need no ground truth at all.

``metrics`` and ``scorecard`` are shared across all tiers. The correctness-
critical pieces (ground-truth construction, metric definitions, regression
direction semantics) live here; the CLI runner and real-data wiring build on
top of them.
"""

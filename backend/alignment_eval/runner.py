"""Real-data orchestration for the three evaluation tiers.

This module is the "plumbing" layer: it loads real MIDI files, drives the
frozen ``metrics``/``perturbations``/``scorecard`` API against them, and
writes namespaced scorecard entries. It contains no metric definitions and no
ground truth of its own -- Tier 0 ground truth still comes entirely from
``perturbations``; Tier 1/2 ground truth comes entirely from the manifest
(human-supplied reference-level facts), never from the aligner under test.

Split out of ``scripts/eval_alignment.py`` so the real-data pytest wrapper
(``tests/test_alignment_eval_realdata.py``) can call the exact same tier
runners the CLI uses, instead of re-deriving the orchestration.
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Callable
from pathlib import Path

from alignment_eval import metrics, perturbations
from alignment_eval.manifest import ManifestEntry
from alignment_eval.perturbations import GroundTruth
from app.alignment.base import ReferencePiece
from app.alignment.dtw_aligner import DTWSequenceAligner
from app.schemas.note import NoteEvent, SegmentBoundary
from app.services.midi_processor import MidiProcessingError, MidiProcessor
from app.services.score_import import ScoreImportError, import_score, is_score_filename

# A few real references picked to exercise different material: a polyphonic
# prelude, a chordal/contrapuntal one, and a monophonic scale (which also
# carries the "scale" title threshold override). See HANDOFF.md section 2.
TIER0_REPRESENTATIVE_REFS: tuple[str, ...] = ("bach_wtc1_Prelude1", "bach_wtc2_Prelude7", "C_major_scale_01")

# (scorecard label, ground-truth builder). Builders take reference_notes and
# return a GroundTruth; defaults match the hermetic tests in
# tests/test_alignment_eval.py so the real-data numbers are comparable to them.
PERTURBATION_BUILDERS: tuple[tuple[str, Callable[[list[NoteEvent]], GroundTruth]], ...] = (
    ("identity", perturbations.identity),
    ("tempo_scale_0_8", lambda ref: perturbations.tempo_scale(ref, 0.8)),
    ("tempo_scale_1_25", lambda ref: perturbations.tempo_scale(ref, 1.25)),
    ("drop_passage", perturbations.drop_passage),
    ("inject_wrong_notes", perturbations.inject_wrong_notes),
    ("roll_chords", perturbations.roll_chords),
    ("compress", perturbations.compress_time_range),
)

PRELUDE7_REFERENCE_ID = "bach_wtc2_Prelude7"
PRELUDE7_BROKEN_FILE = "20251203_wtc2_prelude7.mid"
PRELUDE7_FIXED_FILE = "20251203_wtc2_prelude7_fixed.mid"


def _mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def load_reference_library(
    references_dir: Path,
    notes: list[str] | None = None,
    scores_dir: Path | None = None,
) -> dict[str, ReferencePiece]:
    """Parse every reference MIDI and score once, keyed by filename stem.

    ``scores_dir`` holds MusicXML scores and defaults to ``scores`` beside
    ``references_dir``; a score replaces a MIDI file of the same name.

    The stem doubles as ``reference_id`` and ``title`` -- titles drive the
    scale/arp threshold overrides in ``DTWSequenceAligner``, and manifests
    name references by their obvious (stem) name.

    A reference file that fails to parse (seen in practice: one corrupt real
    file) is skipped rather than aborting the whole run, with the skip
    recorded in ``notes`` -- the eval should measure reality, not crash on it.
    """
    library: dict[str, ReferencePiece] = {}
    paths = sorted({*references_dir.glob("*.mid"), *references_dir.glob("*.midi")})
    for path in paths:
        stem = path.stem
        try:
            ref_notes = MidiProcessor(str(path)).extract_notes()
        except MidiProcessingError as exc:
            if notes is not None:
                notes.append(f"reference library: could not parse {path.name}, skipped ({exc})")
            continue
        library[stem] = ReferencePiece(reference_id=stem, notes=ref_notes, title=stem)

    scores_dir = scores_dir or references_dir.parent / "scores"
    for path in sorted(scores_dir.glob("*")) if scores_dir.is_dir() else []:
        if not is_score_filename(path.name):
            continue
        try:
            score = import_score(path.read_bytes())
        except ScoreImportError as exc:
            if notes is not None:
                notes.append(f"reference library: could not parse {path.name}, skipped ({exc})")
            continue
        library[path.stem] = ReferencePiece(reference_id=path.stem, notes=score.notes, title=path.stem)
    return library


def run_tier0(
    aligner: DTWSequenceAligner,
    reference_library: dict[str, ReferencePiece],
    out_metrics: dict[str, float],
    notes: list[str],
    representative_refs: tuple[str, ...] = TIER0_REPRESENTATIVE_REFS,
) -> None:
    """Run every synthetic perturbation over a few real references and record
    averaged recall/precision/false_match_rate per perturbation, namespaced
    ``tier0.<perturbation>.<metric>``.

    ``compress`` additionally records ``tier0.compress.tail_recall`` -- the
    tracked (soft, non-failing) trill-tail-drop probe from
    trill_alignment_investigation.md.
    """
    available_refs = [ref_id for ref_id in representative_refs if ref_id in reference_library]
    for missing in set(representative_refs) - set(available_refs):
        notes.append(f"tier0: representative reference {missing!r} not found in reference library, skipping it")

    for label, builder in PERTURBATION_BUILDERS:
        recalls: list[float] = []
        precisions: list[float] = []
        false_match_rates: list[float] = []
        tail_recalls: list[float] = []
        for ref_id in available_refs:
            piece = reference_library[ref_id]
            truth = builder(piece.notes)
            pairs = aligner.fine_align(
                truth.practice_notes,
                piece.notes,
                reference_title=piece.title,
                reference_pattern_family=piece.pattern_family,
            )
            scores = metrics.pairing_scores(pairs, truth, piece.notes)
            recalls.append(scores["recall"])
            precisions.append(scores["precision"])
            false_match_rates.append(scores["false_match_rate"])
            if label == "compress":
                tail = metrics.pairing_recall_in_ref_range(pairs, truth, piece.notes, truth.meta["after_ref_indices"])
                if tail is not None:
                    tail_recalls.append(tail)

        if recalls:
            out_metrics[f"tier0.{label}.recall"] = statistics.mean(recalls)
            out_metrics[f"tier0.{label}.precision"] = statistics.mean(precisions)
            out_metrics[f"tier0.{label}.false_match_rate"] = statistics.mean(false_match_rates)
        else:
            notes.append(f"tier0.{label}: no representative reference available, metric omitted")

        if label == "compress":
            tail_mean = _mean(tail_recalls)
            if tail_mean is not None:
                out_metrics["tier0.compress.tail_recall"] = tail_mean
            else:
                notes.append("tier0.compress.tail_recall: no reference material fell after the compressed region")


def _check_ordered(entry: ManifestEntry, boundaries: list[SegmentBoundary]) -> bool:
    """True iff the manifest's expected references appear, among those that
    were actually found, in the listed order.

    Order is judged by each reference's *highest-confidence* coarse match,
    not its earliest one. Real data (scale/arp material especially) is prone
    to low-confidence cross-matches -- a later scale can spuriously match a
    few seconds into an earlier, musically similar one -- so using the
    earliest occurrence is not robust: a real Db-scale match can get sorted
    before its true position by a spurious low-confidence Db hit sitting
    inside the C-scale's true segment. Best-confidence is the aligner's own
    judgment of where a reference actually occurred.
    """
    expected_order: list[str] = []
    seen: set[str] = set()
    for ref_id in entry.contains:
        canonical = next(iter(entry.canonicalize({ref_id})))
        if canonical not in seen:
            seen.add(canonical)
            expected_order.append(canonical)

    best_start: dict[str, float] = {}
    best_confidence: dict[str, float] = {}
    for boundary in boundaries:
        canonical = next(iter(entry.canonicalize({boundary.reference_id})))
        if canonical not in seen:
            continue
        if canonical not in best_confidence or boundary.confidence_score > best_confidence[canonical]:
            best_confidence[canonical] = boundary.confidence_score
            best_start[canonical] = boundary.start_time

    present_expected = [ref_id for ref_id in expected_order if ref_id in best_start]
    actual_order = sorted(present_expected, key=lambda ref_id: best_start[ref_id])
    return actual_order == present_expected


def run_tier1(
    aligner: DTWSequenceAligner,
    reference_library: dict[str, ReferencePiece],
    performance_dir: Path,
    manifest: dict[str, ManifestEntry],
    out_metrics: dict[str, float],
    notes: list[str],
    coarse_time_acc: list[float],
) -> tuple[dict[str, list[SegmentBoundary]], dict[str, list[NoteEvent]]]:
    """Coarse-identify + fine-score each manifest practice file.

    Records, per file (keyed by filename stem):
    - ``tier1.<file>.identification.{precision,recall,...}`` from
      ``coarse_align`` vs. the manifest's ``contains`` list.
    - ``tier1.<file>.<ref_id>.coverage`` / ``.monotonicity.{violations,violation_rate}``
      from ``fine_align`` on that reference's best-matched coarse segment.
    - ``tier1.<file>.ordered_correct`` if the manifest marks ``ordered: true``.

    Returns the per-file coarse boundaries and practice notes so Tier 2 can
    reuse them without re-parsing MIDI or re-running the (expensive) coarse
    stage.
    """
    library_list = list(reference_library.values())
    boundaries_by_file: dict[str, list[SegmentBoundary]] = {}
    practice_notes_by_file: dict[str, list[NoteEvent]] = {}

    for practice_filename, entry in manifest.items():
        key = Path(practice_filename).stem
        practice_path = performance_dir / practice_filename
        if not practice_path.exists():
            notes.append(f"tier1: manifest practice file not found on disk: {practice_filename}")
            continue

        practice_notes = MidiProcessor(str(practice_path)).extract_notes()
        practice_notes_by_file[practice_filename] = practice_notes

        coarse_t0 = time.perf_counter()
        boundaries = aligner.coarse_align(practice_notes, library_list)
        coarse_time_acc[0] += time.perf_counter() - coarse_t0
        boundaries_by_file[practice_filename] = boundaries

        found_ids = entry.canonicalize({b.reference_id for b in boundaries})
        expected_ids = entry.canonicalize(set(entry.contains))
        id_scores = metrics.identification_scores(found_ids, expected_ids)
        for metric_name, value in id_scores.items():
            out_metrics[f"tier1.{key}.identification.{metric_name}"] = value

        # Ranking-aware companions to the set metrics above. precision@5 uses
        # raw (un-canonicalized) contains as the expected set: an alias-group
        # member ranking high is genuinely a correct top hit. target_rank is
        # only unambiguous when the file has a single expected piece (the
        # prelude7 case, where "did the true piece rank #1" is the headline).
        out_metrics[f"tier1.{key}.identification.precision_at_5"] = metrics.identification_precision_at_k(
            boundaries, set(entry.contains), k=5
        )
        canonical_expected = entry.canonicalize(set(entry.contains))
        if len(canonical_expected) == 1:
            target_id = next(iter(entry.contains))
            rank = metrics.identification_target_rank(boundaries, target_id)
            if rank is not None:
                out_metrics[f"tier1.{key}.identification.target_rank"] = float(rank)
            else:
                notes.append(f"tier1[{practice_filename}]: target reference {target_id!r} never matched (no rank)")

        for ref_id in entry.contains:
            if ref_id not in reference_library:
                notes.append(f"tier1[{practice_filename}]: expected reference {ref_id!r} not in reference library on disk")
                continue
            ref_piece = reference_library[ref_id]
            ref_canonical = entry.canonicalize({ref_id})
            candidates = [b for b in boundaries if entry.canonicalize({b.reference_id}) == ref_canonical]
            if not candidates:
                notes.append(f"tier1[{practice_filename}]: no coarse match found for expected reference {ref_id!r}")
                continue
            best = max(candidates, key=lambda b: b.confidence_score)
            segment = [n for n in practice_notes if best.start_time <= n.onset <= best.end_time]
            pairs = aligner.fine_align(
                segment,
                ref_piece.notes,
                reference_title=ref_piece.title,
                reference_pattern_family=ref_piece.pattern_family,
            )
            out_metrics[f"tier1.{key}.{ref_id}.coverage"] = metrics.reference_coverage(pairs, len(ref_piece.notes))
            mono = metrics.monotonicity(pairs, segment, ref_piece.notes)
            out_metrics[f"tier1.{key}.{ref_id}.monotonicity.violations"] = mono["violations"]
            out_metrics[f"tier1.{key}.{ref_id}.monotonicity.violation_rate"] = mono["violation_rate"]
            out_metrics[f"tier1.{key}.{ref_id}.monotonicity.raw_violations"] = mono["raw_violations"]

        if entry.ordered:
            out_metrics[f"tier1.{key}.ordered_correct"] = 1.0 if _check_ordered(entry, boundaries) else 0.0

    return boundaries_by_file, practice_notes_by_file


def run_tier2(
    aligner: DTWSequenceAligner,
    reference_library: dict[str, ReferencePiece],
    boundaries_by_file: dict[str, list[SegmentBoundary]],
    practice_notes_by_file: dict[str, list[NoteEvent]],
    out_metrics: dict[str, float],
    notes: list[str],
) -> None:
    """Differential prelude7 (broken restart vs. fixed) check -- no labels
    needed, only the relative comparison. Records:
    - ``tier2.prelude7.coverage_fixed_ge_broken`` (1.0/0.0)
    plus the raw coverage numbers behind it, and the raw repeat counts
    (informational only -- see ``repeat_evidence``'s docstring: the
    broken file's restart is a short replayed passage, not a full second
    playthrough, so ">=2 coarse matches" was never a valid invariant for
    this file and is not gated on).
    """
    if PRELUDE7_BROKEN_FILE not in boundaries_by_file or PRELUDE7_FIXED_FILE not in boundaries_by_file:
        notes.append("tier2: prelude7 broken/fixed pair missing from Tier 1 run, skipping differential")
        return
    if PRELUDE7_REFERENCE_ID not in reference_library:
        notes.append(f"tier2: reference {PRELUDE7_REFERENCE_ID!r} not in reference library, skipping differential")
        return

    ref_piece = reference_library[PRELUDE7_REFERENCE_ID]

    def coverage_for(filename: str) -> float:
        candidates = [b for b in boundaries_by_file[filename] if b.reference_id == PRELUDE7_REFERENCE_ID]
        if not candidates:
            return 0.0
        best = max(candidates, key=lambda b: b.confidence_score)
        practice_notes = practice_notes_by_file[filename]
        segment = [n for n in practice_notes if best.start_time <= n.onset <= best.end_time]
        pairs = aligner.fine_align(
            segment,
            ref_piece.notes,
            reference_title=ref_piece.title,
            reference_pattern_family=ref_piece.pattern_family,
        )
        return metrics.reference_coverage(pairs, len(ref_piece.notes))

    broken_coverage = coverage_for(PRELUDE7_BROKEN_FILE)
    fixed_coverage = coverage_for(PRELUDE7_FIXED_FILE)
    broken_repeats = metrics.repeat_evidence(boundaries_by_file[PRELUDE7_BROKEN_FILE], PRELUDE7_REFERENCE_ID)
    fixed_repeats = metrics.repeat_evidence(boundaries_by_file[PRELUDE7_FIXED_FILE], PRELUDE7_REFERENCE_ID)

    out_metrics["tier2.prelude7.broken_coverage"] = broken_coverage
    out_metrics["tier2.prelude7.fixed_coverage"] = fixed_coverage
    out_metrics["tier2.prelude7.coverage_fixed_ge_broken"] = 1.0 if fixed_coverage >= broken_coverage else 0.0
    out_metrics["tier2.prelude7.broken_repeat_count"] = float(broken_repeats)
    out_metrics["tier2.prelude7.fixed_repeat_count"] = float(fixed_repeats)

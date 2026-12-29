"""Sequence aligner built on chord-set grouping and affine-gap local alignment.

Orchestrates three independent pieces to implement the ``SequenceAligner``
interface:

- ``chord_grouping``: decides what counts as one "chord event" on the
  reference side (clean/quantized data) vs. the performance side (a human
  can roll a chord past any fixed timing window).
- ``chord_alignment``: a generic affine-gap local (Smith-Waterman) sequence
  aligner over those chord events, using Jaccard pitch-set distance. Local
  alignment gives free start/end endpoints and tolerates dropped/extra
  passages without the hard note-level monotonicity that classic DTW over
  raw pitches imposes.
- ``note_assignment``: once a chord-to-chord time correspondence exists,
  resolves the actual note-to-note pairs with windowed Hungarian pitch
  assignment, which is what correctly handles rolled-vs-block chords,
  swapped note order, and one-wrong-note-in-a-chord.

Named ``ChordSequenceAligner``; ``DTWSequenceAligner`` is kept as an alias
for import stability, since the algorithm is no longer classic DTW.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from app.alignment.base import ReferencePiece, SequenceAligner
from app.alignment.chord_alignment import (
    LocalAlignmentMatch,
    chord_distance,
    glocal_align,
    interpolate_time_map,
    local_align,
    match_query_length,
    top_k_matches,
)
from app.alignment.chord_grouping import NoteChord, group_performance_chords, group_reference_chords
from app.alignment.note_assignment import assign_notes_for_chord_pair, rescue_rolled_notes
from app.alignment.played_range import limit_to_played_range
from app.schemas.note import NoteEvent, SegmentBoundary


class ChordSequenceAligner(SequenceAligner):
    """Chord-set affine-gap local alignment, with windowed Hungarian note assignment."""

    def __init__(
        self,
        reference_chord_window_ms: float = 30.0,
        performance_chord_adjacent_gap_ms: float = 70.0,
        performance_chord_span_ms: float = 350.0,
        gap_open: float = 0.7,
        gap_extend: float = 0.25,
        match_bonus: float = 1.0,
        # Lower than match_bonus on purpose: with a symmetric 1.0/1.0 split the
        # breakeven similarity is 0.5, so a single wrong note in a 3-note chord
        # (2/4 Jaccard overlap) lands exactly on the boundary and can get
        # dropped from the alignment path entirely -- losing the 2 correct
        # notes along with the 1 wrong one. 0.5 moves the breakeven to ~0.33,
        # so small chords tolerate one wrong/extra note without vanishing.
        mismatch_penalty: float = 0.5,
        coarse_max_matches_per_reference: int = 8,
        min_average_score: float = 0.65,
        min_average_score_overrides: Mapping[str, float] | None = None,
        # This is now a mean-Jaccard-similarity threshold over the chords
        # glocal_align actually matched (see fine_align), not a per-chord
        # average over the full forced query span -- calibrated against
        # real repro data: known-good real matches land at 0.72-0.96, a
        # wrong reference scores no match at all (raw score <= 0, rejected
        # before this check is even reached).
        fine_min_average_score: float = 0.6,
        fine_min_average_score_overrides: Mapping[str, float] | None = None,
        note_window_ms: float = 200.0,
        max_pitch_distance: float = 12.0,
        min_reference_chords: int = 3,
        # Coarse identification requires a match to explain at least this
        # fraction of the *reference*, not just to score well over whatever
        # short span it happens to cover. Without it, a 3-8 chord incidental
        # coincidence (a shared cadence, a scale/arp fragment) scores a
        # perfect per-chord average and outranks the genuine full-length
        # match -- empirically burying the true piece ~50th behind 60+ false
        # positives. Coverage-weighting the confidence plus this floor put the
        # true piece back at rank 1 with zero false positives on real data.
        # Kept modest (0.3) so a genuinely partial practice (a student who
        # played only the first third of a piece) still registers.
        coarse_min_reference_coverage: float = 0.3,
        # Seed prefilter: coarse_align's full chord-based top_k_matches costs
        # O(len(reference_chords) * len(practice_chords)) *per reference*,
        # paid in full even for the large majority of references that never
        # appear in a given practice at all. Before running that expensive
        # DP, a raw-pitch k-mer index of the *whole* practice (built once,
        # shared across every reference) locates candidate windows in
        # O(len(reference) + len(practice)) per reference: slide a
        # seed_kmer_length-note window across the reference's own raw pitch
        # sequence and look up each exact tuple in the index. References with
        # no hit anywhere skip the expensive DP entirely; references that do
        # hit only run it over a padded slice of the practice instead of the
        # full length. This is deliberately a presence/rough-location filter,
        # not a scored match -- real acceptance still happens in the
        # unchanged full top_k_matches call that follows. See
        # coarse_align_seed_prefilter_plan.md for the design rationale.
        seed_kmer_length: int = 7,
        seed_window_padding_chords: int = 50,
        # A real occurrence can have an internal stretch with zero exact
        # k-mer hits -- e.g. a fast alternating passage the reference keeps
        # as single notes but the performance grouper merges into chords
        # (see trill_alignment_investigation.md), which breaks every
        # k-length exact pitch run through it. That splits what should be
        # one window into two, and each half then only finds a fragment of
        # the true match. This tolerance lets nearby windows for the *same*
        # reference bridge such a gap and get searched as one window, at the
        # cost of a somewhat larger (but still bounded, nowhere near
        # full-practice-length) search. Deliberately larger than
        # seed_window_padding_chords, which is sized for ordinary boundary
        # slop, not a whole dropped passage.
        seed_window_stitch_chords: int = 250,
    ):
        self.reference_chord_window_ms = reference_chord_window_ms
        self.performance_chord_adjacent_gap_ms = performance_chord_adjacent_gap_ms
        self.performance_chord_span_ms = performance_chord_span_ms
        self.gap_open = gap_open
        self.gap_extend = gap_extend
        self.match_bonus = match_bonus
        self.mismatch_penalty = mismatch_penalty
        self.coarse_max_matches_per_reference = max(1, coarse_max_matches_per_reference)
        self.note_window_ms = note_window_ms
        self.max_pitch_distance = max_pitch_distance
        self.min_reference_chords = min_reference_chords
        self.coarse_min_reference_coverage = coarse_min_reference_coverage
        self.seed_kmer_length = max(1, seed_kmer_length)
        self.seed_window_padding_chords = max(0, seed_window_padding_chords)
        self.seed_window_stitch_chords = max(0, seed_window_stitch_chords)

        # A repertoire-class override knob: scales/arpeggios are highly
        # repetitive and prone to false-positive matches against unrelated
        # material, so they get a stricter (higher) minimum average score.
        score_defaults = {"arp": 0.72, "scale": 0.72, "default": min_average_score}
        fine_score_defaults = {"arp": 0.68, "scale": 0.68, "default": fine_min_average_score}
        self.min_average_score = {**score_defaults, **(dict(min_average_score_overrides) if min_average_score_overrides else {})}
        self.fine_min_average_score = {
            **fine_score_defaults,
            **(dict(fine_min_average_score_overrides) if fine_min_average_score_overrides else {}),
        }

    def coarse_align(
        self,
        practice_notes: list[NoteEvent],
        reference_library: list[ReferencePiece],
    ) -> list[SegmentBoundary]:
        if not practice_notes:
            return []

        practice_chords = group_performance_chords(
            practice_notes,
            max_adjacent_gap_ms=self.performance_chord_adjacent_gap_ms,
            max_span_ms=self.performance_chord_span_ms,
        )
        if not practice_chords:
            return []

        practice_pitch_series = [chord.pitches for chord in practice_chords]
        seed_index, chord_of_note_position = self._build_seed_index(practice_notes, practice_chords)

        candidates: list[SegmentBoundary] = []
        for reference in reference_library:
            if not reference.notes:
                continue
            reference_chords = group_reference_chords(reference.notes, window_ms=self.reference_chord_window_ms)
            if len(reference_chords) < self.min_reference_chords:
                continue

            windows = self._seed_candidate_windows(
                reference.notes, seed_index, chord_of_note_position, len(practice_chords)
            )
            if not windows:
                continue

            ref_class = self._reference_class(reference.title, reference.pattern_family)
            threshold = self.min_average_score.get(ref_class, self.min_average_score["default"])
            reference_chord_count = len(reference_chords)
            reference_query = [chord.pitches for chord in reference_chords]

            reference_candidates = []
            for window_start, window_end in windows:
                matches = top_k_matches(
                    reference_query,
                    practice_pitch_series[window_start:window_end],
                    distance_fn=chord_distance,
                    gap_open=self.gap_open,
                    gap_extend=self.gap_extend,
                    match_bonus=self.match_bonus,
                    mismatch_penalty=self.mismatch_penalty,
                    k=self.coarse_max_matches_per_reference,
                    min_average_score=threshold,
                    min_query_length=self.min_reference_chords,
                )
                for match in matches:
                    coverage = match_query_length(match) / reference_chord_count
                    if coverage < self.coarse_min_reference_coverage:
                        continue
                    global_match = self._offset_match(match, window_start)
                    boundary = self._boundary_from_match(
                        reference, practice_notes, practice_chords, global_match, coverage, ref_class, threshold
                    )
                    if boundary is not None:
                        reference_candidates.append(boundary)

                glocal_boundary = self._glocal_rescore_boundary(
                    reference,
                    practice_notes,
                    practice_chords,
                    reference_chords,
                    window_start,
                    window_end,
                    threshold,
                    ref_class,
                )
                if glocal_boundary is not None:
                    reference_candidates.append(glocal_boundary)
            candidates.extend(self._dedupe_overlapping_boundaries(reference_candidates))

        return sorted(candidates, key=lambda boundary: (boundary.start_time, -boundary.confidence_score))

    def _build_seed_index(
        self,
        practice_notes: list[NoteEvent],
        practice_chords: list[NoteChord],
    ) -> tuple[dict[tuple[int, ...], list[int]], list[int]]:
        """Build a raw-pitch k-mer index of the whole practice, once per call.

        ``practice_chords`` is a partition of the practice notes into
        consecutive runs in onset order (``group_performance_chords`` never
        reorders), so flattening each chord's ``note_indices`` in order
        reconstructs the exact onset-sorted pitch sequence without re-sorting.
        Returns the k-mer index (tuple of ``k`` consecutive pitches -> list of
        positions in that flattened sequence) and a parallel array mapping
        each position to its chord index, for translating a hit position into
        a practice-chord window.
        """
        sorted_pitches: list[int] = []
        chord_of_position: list[int] = []
        for chord_index, chord in enumerate(practice_chords):
            for note_index in chord.note_indices:
                sorted_pitches.append(practice_notes[note_index].pitch)
                chord_of_position.append(chord_index)

        k = self.seed_kmer_length
        index: dict[tuple[int, ...], list[int]] = {}
        for position in range(len(sorted_pitches) - k + 1):
            key = tuple(sorted_pitches[position : position + k])
            index.setdefault(key, []).append(position)
        return index, chord_of_position

    def _seed_candidate_windows(
        self,
        reference_notes: list[NoteEvent],
        seed_index: dict[tuple[int, ...], list[int]],
        chord_of_note_position: list[int],
        practice_chord_count: int,
    ) -> list[tuple[int, int]]:
        """Find padded practice-chord windows likely to contain this reference.

        Slides a ``seed_kmer_length``-note window across the reference's own
        raw pitch sequence and looks up each exact tuple in the practice's
        k-mer index -- O(len(reference)) plus O(hits), independent of the
        practice's length, instead of the O(len(reference) * len(practice))
        full DP. A reference too short to form even one k-mer is left
        unfiltered (the full search is already cheap at that size). Returns
        [] if not a single k-mer from anywhere in the reference appears
        anywhere in the practice -- a very low bar to clear for any
        performance that gets a meaningful fraction of the piece right.
        """
        k = self.seed_kmer_length
        ordered_pitches = [note.pitch for note in sorted(reference_notes, key=lambda note: (note.onset, note.pitch))]
        if len(ordered_pitches) < k:
            return [(0, practice_chord_count)]

        hit_positions: set[int] = set()
        for position in range(len(ordered_pitches) - k + 1):
            key = tuple(ordered_pitches[position : position + k])
            hit_positions.update(seed_index.get(key, ()))
        if not hit_positions:
            return []

        padded = [
            (
                max(0, chord_of_note_position[position] - self.seed_window_padding_chords),
                min(practice_chord_count, chord_of_note_position[position] + 1 + self.seed_window_padding_chords),
            )
            for position in hit_positions
        ]
        return self._merge_windows(padded, gap_tolerance=self.seed_window_stitch_chords)

    def _merge_windows(self, windows: list[tuple[int, int]], gap_tolerance: int = 0) -> list[tuple[int, int]]:
        if not windows:
            return []
        ordered = sorted(windows)
        merged = [ordered[0]]
        for start, end in ordered[1:]:
            last_start, last_end = merged[-1]
            if start <= last_end + gap_tolerance:
                merged[-1] = (last_start, max(last_end, end))
            else:
                merged.append((start, end))
        return merged

    def _offset_match(self, match: LocalAlignmentMatch, offset: int) -> LocalAlignmentMatch:
        if offset == 0:
            return match
        series_start, series_end = match.series_range
        return replace(
            match,
            series_range=(series_start + offset, series_end + offset),
            pairs=tuple((query_idx, series_idx + offset) for query_idx, series_idx in match.pairs),
        )

    def fine_align(
        self,
        practice_segment: list[NoteEvent],
        reference_notes: list[NoteEvent],
        reference_title: str | None = None,
        reference_pattern_family: str | None = None,
    ) -> list[tuple[int, int]]:
        if not practice_segment or not reference_notes:
            return []

        reference_chords = group_reference_chords(reference_notes, window_ms=self.reference_chord_window_ms)
        practice_chords = group_performance_chords(
            practice_segment,
            max_adjacent_gap_ms=self.performance_chord_adjacent_gap_ms,
            max_span_ms=self.performance_chord_span_ms,
        )
        if len(reference_chords) < self.min_reference_chords or not practice_chords:
            return []

        ref_class = self._reference_class(reference_title, reference_pattern_family)
        threshold = self.fine_min_average_score.get(ref_class, self.fine_min_average_score["default"])
        match = glocal_align(
            [chord.pitches for chord in reference_chords],
            [chord.pitches for chord in practice_chords],
            distance_fn=chord_distance,
            gap_open=self.gap_open,
            gap_extend=self.gap_extend,
            match_bonus=self.match_bonus,
            mismatch_penalty=self.mismatch_penalty,
        )
        if match is None:
            return []
        # glocal_align forces the query (reference) to be fully spanned, so
        # match_query_length is always len(reference_chords) -- a bad patch
        # or a genuinely unplayed remainder shows up as bounded gap cost
        # baked into match.score, not as a shorter query_range. That makes
        # "score averaged over the full forced span" a meaningless quality
        # signal (it dilutes with however much of the reference had to be
        # gapped through). Quality is judged instead on the chords that
        # actually got a real (diagonal) correspondence.
        if not match.pairs:
            return []
        mean_similarity = sum(
            1.0 - chord_distance(reference_chords[ref_idx].pitches, practice_chords[practice_idx].pitches)
            for ref_idx, practice_idx in match.pairs
        ) / len(match.pairs)
        if mean_similarity < threshold:
            return []

        query_onsets = [chord.onset for chord in reference_chords]
        series_onsets = [chord.onset for chord in practice_chords]
        mapped_time_by_ref_chord = interpolate_time_map(match.pairs, query_onsets, series_onsets)

        pairs: list[tuple[int, int]] = []
        for ref_chord_idx, mapped_time in mapped_time_by_ref_chord.items():
            local_pairs = assign_notes_for_chord_pair(
                reference_chords[ref_chord_idx],
                reference_notes,
                practice_segment,
                mapped_time=mapped_time,
                window_ms=self.note_window_ms,
                max_pitch_distance=self.max_pitch_distance,
            )
            pairs.extend(local_pairs)

        pairs = self._dedupe_pairs(pairs)
        pairs.extend(rescue_rolled_notes(reference_chords, reference_notes, practice_segment, pairs))
        if ref_class == "default":  # drills are bounded by the pattern detector
            pairs = limit_to_played_range(pairs, practice_segment, reference_notes)
        return sorted(pairs, key=lambda pair: (pair[1], pair[0]))

    def _boundary_from_match(
        self,
        reference: ReferencePiece,
        practice_notes: list[NoteEvent],
        practice_chords: list[NoteChord],
        match: LocalAlignmentMatch,
        coverage: float,
        ref_class: str,
        threshold: float,
    ) -> SegmentBoundary | None:
        # Confidence blends how *well* the matched span scored with how *much*
        # of the reference it covered, so a short-but-perfect incidental
        # fragment cannot outrank a long, genuinely-good match. Coverage is
        # already clamped to the floor in ``coarse_align``; cap at 1.0 for
        # safety against tiny end-gap rounding.
        confidence = self._score_to_confidence(match.score, match_query_length(match)) * min(coverage, 1.0)
        # top_k_matches already gated on the *raw* average score (quality of
        # the matched span alone); a low-coverage match can still clear that
        # gate and land here with a materially lower *reported* confidence.
        # Scales/arps are short and share most of their notes with an
        # adjacent key or the other hand's version of the same key (see
        # coarse_align_glocal_rescore_plan.md's Db/Gb-major-scale case and
        # its arp/lh-vs-rh analogue), so this is exactly where that
        # incidental overlap shows up as a phantom low-confidence match.
        # "default"-class pieces don't have this specific overlap problem,
        # so they're left on the lenient (quality-only) gate.
        if ref_class in ("arp", "scale") and confidence < threshold:
            return None
        start_time, end_time = self._time_span_from_series_range(match, practice_notes, practice_chords)
        return SegmentBoundary(
            reference_id=reference.reference_id,
            start_time=round(start_time, 3),
            end_time=round(max(end_time, start_time + 1.0), 3),
            confidence_score=round(confidence, 4),
        )

    def _time_span_from_series_range(
        self,
        match: LocalAlignmentMatch,
        practice_notes: list[NoteEvent],
        practice_chords: list[NoteChord],
    ) -> tuple[float, float]:
        series_start, series_end = match.series_range
        matched_note_indices = [
            idx for chord in practice_chords[series_start : series_end + 1] for idx in chord.note_indices
        ]
        start_time = min(practice_notes[idx].onset for idx in matched_note_indices)
        end_time = max(practice_notes[idx].onset + practice_notes[idx].duration for idx in matched_note_indices)
        return start_time, end_time

    def _glocal_rescore_boundary(
        self,
        reference: ReferencePiece,
        practice_notes: list[NoteEvent],
        practice_chords: list[NoteChord],
        reference_chords: list[NoteChord],
        window_start: int,
        window_end: int,
        threshold: float,
        ref_class: str,
    ) -> SegmentBoundary | None:
        """Re-score a candidate window with ``glocal_align`` (forced full
        reference span, no interior zero-floor) as a second opinion beside
        the restart-capable ``local_align`` search above.

        ``local_align``/``top_k_matches`` can truncate at a bad
        grouping-mismatch patch -- e.g. a fast alternating passage the
        reference keeps as single notes but the performance grouper merges
        into chords -- exactly the way ``fine_align`` used to before its
        glocal fix, losing coverage and therefore confidence for a piece
        that's genuinely, almost entirely, present (see
        coarse_align_glocal_rescore_plan.md). This runs once per window
        (not top_k_matches' up-to-k loop) and is added as one more boundary
        candidate alongside local_align's; ``_dedupe_overlapping_boundaries``
        picks whichever of the two (by confidence) wins for any overlapping
        span, so genuinely separate local matches (distinct repeats) are
        untouched when this scores lower or doesn't overlap them.
        """
        window_chords = practice_chords[window_start:window_end]
        match = glocal_align(
            [chord.pitches for chord in reference_chords],
            [chord.pitches for chord in window_chords],
            distance_fn=chord_distance,
            gap_open=self.gap_open,
            gap_extend=self.gap_extend,
            match_bonus=self.match_bonus,
            mismatch_penalty=self.mismatch_penalty,
        )
        if match is None or not match.pairs:
            return None

        coverage = len(match.pairs) / len(reference_chords)
        if coverage < self.coarse_min_reference_coverage:
            return None

        mean_similarity = sum(
            1.0 - chord_distance(reference_chords[ref_idx].pitches, window_chords[practice_idx].pitches)
            for ref_idx, practice_idx in match.pairs
        ) / len(match.pairs)
        if mean_similarity < threshold:
            return None

        confidence = mean_similarity * min(coverage, 1.0)
        # Quality-only gating (above) exists so a genuinely-present piece
        # whose *coverage* got knocked down by a grouping-mismatch patch
        # (the trill case this rescore targets) still surfaces despite a
        # diluted confidence -- that's specific to "default"-class pieces.
        # Scales/arps don't have that failure mode, and closely related
        # keys share most of their notes (e.g. Db/Gb major share 6 of 7),
        # so the same leniency here just admits a neighboring-key scale as
        # a low-but-nonzero-confidence phantom match. Hold arp/scale to the
        # *reported* confidence clearing the threshold, not just quality.
        if ref_class in ("arp", "scale") and confidence < threshold:
            return None

        global_match = self._offset_match(match, window_start)
        start_time, end_time = self._time_span_from_series_range(global_match, practice_notes, practice_chords)
        return SegmentBoundary(
            reference_id=reference.reference_id,
            start_time=round(start_time, 3),
            end_time=round(max(end_time, start_time + 1.0), 3),
            confidence_score=round(min(max(confidence, 0.0), 1.0), 4),
        )

    def _score_to_confidence(self, score: float, query_length: int) -> float:
        if query_length <= 0:
            return 0.0
        average = score / (self.match_bonus * query_length)
        return min(max(average, 0.0), 1.0)

    def _dedupe_pairs(self, pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
        pairs.sort(key=lambda pair: (pair[1], pair[0]))
        deduped: list[tuple[int, int]] = []
        seen_practice: set[int] = set()
        seen_reference: set[int] = set()
        for practice_idx, ref_idx in pairs:
            if practice_idx in seen_practice or ref_idx in seen_reference:
                continue
            seen_practice.add(practice_idx)
            seen_reference.add(ref_idx)
            deduped.append((practice_idx, ref_idx))
        return deduped

    def _dedupe_overlapping_boundaries(
        self,
        boundaries: list[SegmentBoundary],
    ) -> list[SegmentBoundary]:
        if not boundaries:
            return []

        by_quality = sorted(
            boundaries,
            key=lambda boundary: (
                -boundary.confidence_score,
                boundary.start_time,
                boundary.end_time,
            ),
        )
        selected: list[SegmentBoundary] = []
        for candidate in by_quality:
            if any(self._boundaries_overlap(candidate, existing) for existing in selected):
                continue
            selected.append(candidate)
        return sorted(selected, key=lambda boundary: (boundary.start_time, -boundary.confidence_score))

    def _boundaries_overlap(self, first: SegmentBoundary, second: SegmentBoundary) -> bool:
        return not (first.end_time < second.start_time or second.end_time < first.start_time)

    def _reference_class(self, title: str | None, pattern_family: str | None = None) -> str:
        """Threshold class: from the pattern family when known, else the title.

        A set family is authoritative, so an unrecognised family is "default"
        rather than a title guess.
        """
        if pattern_family:
            if pattern_family.endswith("_arp"):
                return "arp"
            if pattern_family.endswith("_scale"):
                return "scale"
            return "default"
        normalized = (title or "").lower()
        if "arp" in normalized:
            return "arp"
        if "scale" in normalized:
            return "scale"
        return "default"


# Backwards-compatible name; the algorithm is no longer classic DTW.
DTWSequenceAligner = ChordSequenceAligner

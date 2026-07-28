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

Kept as ``DTWSequenceAligner`` for interface/import stability even though
the algorithm is no longer classic DTW.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from app.alignment.base import ReferencePiece, SequenceAligner
from app.alignment.chord_alignment import (
    LocalAlignmentMatch,
    chord_distance,
    interpolate_time_map,
    local_align,
    match_query_length,
    meets_average_score,
    top_k_matches,
)
from app.alignment.chord_grouping import NoteChord, group_performance_chords, group_reference_chords
from app.alignment.note_assignment import assign_notes_for_chord_pair
from app.schemas.note import NoteEvent, SegmentBoundary


class DTWSequenceAligner(SequenceAligner):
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
        fine_min_average_score: float = 0.25,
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

        # A repertoire-class override knob: scales/arpeggios are highly
        # repetitive and prone to false-positive matches against unrelated
        # material, so they get a stricter (higher) minimum average score.
        score_defaults = {"arp": 0.72, "scale": 0.72, "default": min_average_score}
        fine_score_defaults = {"arp": 0.55, "scale": 0.55, "default": fine_min_average_score}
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

            ref_class = self._reference_class(reference.title)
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
                    reference_candidates.append(
                        self._boundary_from_match(reference, practice_notes, practice_chords, global_match, coverage)
                    )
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
        return self._merge_windows(padded)

    def _merge_windows(self, windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if not windows:
            return []
        ordered = sorted(windows)
        merged = [ordered[0]]
        for start, end in ordered[1:]:
            last_start, last_end = merged[-1]
            if start <= last_end:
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

        ref_class = self._reference_class(reference_title)
        threshold = self.fine_min_average_score.get(ref_class, self.fine_min_average_score["default"])
        match = local_align(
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
        if match_query_length(match) < self.min_reference_chords:
            return []
        if not meets_average_score(match, min_average_score=threshold, match_bonus=self.match_bonus):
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

        return self._dedupe_pairs(pairs)

    def _boundary_from_match(
        self,
        reference: ReferencePiece,
        practice_notes: list[NoteEvent],
        practice_chords: list[NoteChord],
        match: LocalAlignmentMatch,
        coverage: float,
    ) -> SegmentBoundary:
        series_start, series_end = match.series_range
        matched_note_indices = [
            idx for chord in practice_chords[series_start : series_end + 1] for idx in chord.note_indices
        ]
        start_time = min(practice_notes[idx].onset for idx in matched_note_indices)
        end_time = max(practice_notes[idx].onset + practice_notes[idx].duration for idx in matched_note_indices)
        # Confidence blends how *well* the matched span scored with how *much*
        # of the reference it covered, so a short-but-perfect incidental
        # fragment cannot outrank a long, genuinely-good match. Coverage is
        # already clamped to the floor in ``coarse_align``; cap at 1.0 for
        # safety against tiny end-gap rounding.
        confidence = self._score_to_confidence(match.score, match_query_length(match)) * min(coverage, 1.0)
        return SegmentBoundary(
            reference_id=reference.reference_id,
            start_time=round(start_time, 3),
            end_time=round(max(end_time, start_time + 1.0), 3),
            confidence_score=round(confidence, 4),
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

    def _reference_class(self, title: str | None) -> str:
        normalized = (title or "").lower()
        if "arp" in normalized:
            return "arp"
        if "scale" in normalized:
            return "scale"
        return "default"

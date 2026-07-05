"""Dynamic Time Warping aligner powered by dtaidistance."""

from __future__ import annotations

from collections.abc import Mapping
import math

from dtaidistance.subsequence import subsequence_alignment

from app.alignment.base import ReferencePiece, SequenceAligner
from app.schemas.note import NoteEvent, SegmentBoundary
from app.services.measure_timing import (
    assign_measure_indices,
    build_measure_anchor_pitches,
    reference_measure_starts_ms,
)


class DTWSequenceAligner(SequenceAligner):
    """Subsequence DTW aligner with local sorting for chord asynchrony."""

    def __init__(
        self,
        coarse_seed_size: int = 50,
        coarse_threshold: float = 0.35,
        local_sort_window_ms: float = 80.0,
        practice_sort_window_ms: float = 50.0,
        coarse_max_matches_per_reference: int = 8,
        coarse_thresholds: Mapping[str, float] | None = None,
        refined_thresholds: Mapping[str, float] | None = None,
        anchor_thresholds: Mapping[str, float] | None = None,
        fine_window_padding_ms: float = 180.0,
    ):
        # Kept for compatibility with existing ingestion metadata and constructor usage.
        self.coarse_seed_size = coarse_seed_size
        self.local_sort_window_ms = local_sort_window_ms
        self.practice_sort_window_ms = practice_sort_window_ms
        self.coarse_max_matches_per_reference = max(1, coarse_max_matches_per_reference)
        self.fine_window_padding_ms = max(fine_window_padding_ms, 0.0)

        coarse_defaults = {"arp": 0.15, "scale": 0.15, "default": coarse_threshold}
        refined_defaults = {"arp": 6.0, "scale": 6.0, "default": 11.0}
        anchor_defaults = {"arp": 0.25, "scale": 0.25, "default": 0.45}
        self.coarse_thresholds = {**coarse_defaults, **(dict(coarse_thresholds) if coarse_thresholds else {})}
        self.refined_thresholds = {**refined_defaults, **(dict(refined_thresholds) if refined_thresholds else {})}
        self.anchor_thresholds = {**anchor_defaults, **(dict(anchor_thresholds) if anchor_thresholds else {})}
        self._measure_starts_cache: dict[tuple[str, int], list[float]] = {}

    def coarse_align(
        self,
        practice_notes: list[NoteEvent],
        reference_library: list[ReferencePiece],
    ) -> list[SegmentBoundary]:
        if not practice_notes:
            return []

        ordered_practice = self._practice_sorted_with_indices(practice_notes)
        sorted_practice_notes = [note for _, note in ordered_practice]
        practice_pitches = [float(note.pitch) for note in sorted_practice_notes]
        candidates: list[SegmentBoundary] = []
        for reference in reference_library:
            if not reference.notes:
                continue
            
            ### TODO: Cache measure starts do not recompute on each upload
            cache_key = self._reference_cache_key(reference.title, reference.notes)
            self._measure_starts_cache[cache_key] = reference_measure_starts_ms(
                reference.notes,
                reference_title=reference.title,
                timing_metadata=reference.timing_metadata,  # if available
            )
            #### The above code should be rewritten to check DB first then compute
            #### We also need code to cache the measure starts in the DB after computation
            ordered_reference = self._locally_sorted_with_indices(reference.notes[:self.coarse_seed_size])
            sorted_reference_notes = [note for _, note in ordered_reference]
            reference_pitches = [float(note.pitch) for note in sorted_reference_notes]
            if len(reference_pitches) < 3:
                continue

            ref_class = self._reference_class(reference.title)
            coarse_threshold = self.coarse_thresholds.get(ref_class, self.coarse_thresholds["default"])
            reference_candidates: list[SegmentBoundary] = []
            sa = subsequence_alignment(reference_pitches, practice_pitches)
            print(reference.title, sa.best_match().value)
            for match in sa.kbest_matches(k=self.coarse_max_matches_per_reference):
                if float(match.value) > coarse_threshold:
                    continue
                segment = getattr(match, "segment", None)
                if not segment or len(segment) != 2:
                    continue

                start_idx = max(0, min(int(segment[0]), len(sorted_practice_notes) - 1))
                end_idx = max(start_idx, min(int(segment[1]), len(sorted_practice_notes) - 1))
                matched_notes = sorted_practice_notes[start_idx : end_idx + 1]
                start_time = min(note.onset for note in matched_notes)
                end_time = max(note.onset + note.duration for note in matched_notes)
                start_note = sorted_practice_notes[start_idx]
                estimated_end = self._estimate_segment_end(
                    sorted_practice_notes,
                    start_idx,
                    sorted_reference_notes,
                )
                confidence = self._distance_to_confidence(float(match.value))
                reference_candidates.append(
                    SegmentBoundary(
                        reference_id=reference.reference_id,
                        start_time=start_time,
                        end_time=round(max(estimated_end, end_time), 3),
                        confidence_score=round(confidence, 4),
                    )
                )

            candidates.extend(self._dedupe_overlapping_boundaries(boundaries=reference_candidates))
        return sorted(candidates, key=lambda boundary: (boundary.start_time, -boundary.confidence_score))
        # ordered_practice = self._practice_sorted_with_indices(practice_notes)
        # sorted_practice_notes = [note for _, note in ordered_practice]
        # practice_pitches = [float(note.pitch) for note in sorted_practice_notes]
        # candidates: list[SegmentBoundary] = []
        # for reference in reference_library:
        #     if not reference.notes:
        #         continue
        #     cache_key = self._reference_cache_key(reference.title, reference.notes)
        #     self._measure_starts_cache[cache_key] = reference_measure_starts_ms(
        #         reference.notes,
        #         reference_title=reference.title,
        #         timing_metadata=reference.timing_metadata,
        #     )
        #     ordered_reference = self._locally_sorted_with_indices(reference.notes)
        #     sorted_reference_notes = [note for _, note in ordered_reference]
        #     reference_pitches = [float(note.pitch) for note in sorted_reference_notes]
        #     if len(reference_pitches) < 3:
        #         continue

        #     ref_class = self._reference_class(reference.title)
        #     coarse_threshold = self.coarse_thresholds.get(ref_class, self.coarse_thresholds["default"])
        #     reference_candidates: list[SegmentBoundary] = []
        #     sa = subsequence_alignment(reference_pitches, practice_pitches)
        #     for match in sa.kbest_matches(k=self.coarse_max_matches_per_reference):
        #         if float(match.value) > coarse_threshold:
        #             continue
        #         segment = getattr(match, "segment", None)
        #         if not segment or len(segment) != 2:
        #             continue

        #         start_idx = max(0, min(int(segment[0]), len(sorted_practice_notes) - 1))
        #         end_idx = max(start_idx, min(int(segment[1]), len(sorted_practice_notes) - 1))
        #         start_note = sorted_practice_notes[start_idx]
        #         estimated_end = self._estimate_segment_end(
        #             sorted_practice_notes,
        #             start_idx,
        #             sorted_reference_notes,
        #         )
        #         segment_end = sorted_practice_notes[end_idx].onset + sorted_practice_notes[end_idx].duration
        #         confidence = self._distance_to_confidence(float(match.value))
        #         reference_candidates.append(
        #             SegmentBoundary(
        #                 reference_id=reference.reference_id,
        #                 start_time=start_note.onset,
        #                 end_time=round(max(estimated_end, segment_end), 3),
        #                 confidence_score=round(confidence, 4),
        #             )
        #         )

        #     candidates.extend(self._dedupe_overlapping_boundaries(boundaries=reference_candidates))
        # return sorted(candidates, key=lambda boundary: (boundary.start_time, -boundary.confidence_score))

    def fine_align(
        self,
        practice_segment: list[NoteEvent],
        reference_notes: list[NoteEvent],
        reference_title: str | None = None,
    ) -> list[tuple[int, int]]:
        if not practice_segment or not reference_notes:
            return []

        ordered_practice = self._practice_sorted_with_indices(practice_segment)
        ordered_reference = self._locally_sorted_with_indices(reference_notes)
        practice_pitches = [float(note.pitch) for _, note in ordered_practice]
        reference_pitches = [float(note.pitch) for _, note in ordered_reference]
        if not practice_pitches or not reference_pitches:
            return []

        ref_class = self._reference_class(reference_title)
        refined_threshold = self.refined_thresholds.get(ref_class, self.refined_thresholds["default"])
        key = self._reference_cache_key(reference_title, reference_notes)
        reference_measure_starts = self._measure_starts_cache.get(key)
        pairs = self._windowed_fine_align(
            ordered_practice=ordered_practice,
            ordered_reference=ordered_reference,
            reference_measure_starts=reference_measure_starts,
            refined_threshold=refined_threshold,
        )
        if not pairs:
            pairs = self._full_sequence_fine_align(
                ordered_practice=ordered_practice,
                ordered_reference=ordered_reference,
                refined_threshold=refined_threshold,
            )
        if not pairs:
            return []

        pairs.sort(key=lambda pair: (pair[0], pair[1]))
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

    def _full_sequence_fine_align(
        self,
        *,
        ordered_practice: list[tuple[int, NoteEvent]],
        ordered_reference: list[tuple[int, NoteEvent]],
        refined_threshold: float,
    ) -> list[tuple[int, int]]:
        practice_pitches = [float(note.pitch) for _, note in ordered_practice]
        reference_pitches = [float(note.pitch) for _, note in ordered_reference]
        sa = subsequence_alignment(reference_pitches, practice_pitches)
        try:
            best_match = sa.best_match()
        except (IndexError, ValueError):
            return []
        if float(best_match.value) > refined_threshold:
            return []
        path = getattr(best_match, "path", None)
        if not path:
            return []

        pairs: list[tuple[int, int]] = []
        for ref_proc_idx, practice_proc_idx in path:
            ref_idx = int(ref_proc_idx)
            practice_idx = int(practice_proc_idx)
            if not (0 <= ref_idx < len(ordered_reference) and 0 <= practice_idx < len(ordered_practice)):
                continue
            pairs.append((ordered_practice[practice_idx][0], ordered_reference[ref_idx][0]))
        return pairs

    def _windowed_fine_align(
        self,
        *,
        ordered_practice: list[tuple[int, NoteEvent]],
        ordered_reference: list[tuple[int, NoteEvent]],
        reference_measure_starts: list[float] | None,
        refined_threshold: float,
    ) -> list[tuple[int, int]]:
        if not reference_measure_starts or len(reference_measure_starts) < 2:
            return []
        practice_notes = [note for _, note in ordered_practice]
        reference_notes = [note for _, note in ordered_reference]
        reference_measures = assign_measure_indices(reference_notes, reference_measure_starts)
        if not reference_measures:
            return []

        practice_span = max(practice_notes[-1].onset - practice_notes[0].onset, 1.0)
        reference_span = max(reference_notes[-1].onset - reference_notes[0].onset, 1.0)
        tempo_ratio = practice_span / reference_span

        pairs: list[tuple[int, int]] = []
        max_measure_idx = max(reference_measures)
        for measure_idx in range(max_measure_idx + 1):
            reference_local_indices = [idx for idx, value in enumerate(reference_measures) if value == measure_idx]
            if len(reference_local_indices) < 2:
                continue
            ref_start = reference_measure_starts[min(measure_idx, len(reference_measure_starts) - 1)]
            if measure_idx + 1 < len(reference_measure_starts):
                ref_end = reference_measure_starts[measure_idx + 1]
            else:
                ref_end = reference_notes[-1].onset + reference_notes[-1].duration
            practice_anchor = practice_notes[0].onset + ((ref_start - reference_notes[0].onset) * tempo_ratio)
            practice_end_anchor = practice_notes[0].onset + ((ref_end - reference_notes[0].onset) * tempo_ratio)
            practice_window_start = practice_anchor - self.fine_window_padding_ms
            practice_window_end = practice_end_anchor + self.fine_window_padding_ms
            practice_local_indices = [
                idx
                for idx, note in enumerate(practice_notes)
                if practice_window_start <= note.onset <= practice_window_end
            ]
            if len(practice_local_indices) < 2:
                continue

            reference_local_notes = [reference_notes[idx] for idx in reference_local_indices]
            practice_local_notes = [practice_notes[idx] for idx in practice_local_indices]
            sa = subsequence_alignment(
                [float(note.pitch) for note in reference_local_notes],
                [float(note.pitch) for note in practice_local_notes],
            )
            try:
                match = sa.best_match()
            except (IndexError, ValueError):
                continue
            if float(match.value) > refined_threshold:
                continue
            path = getattr(match, "path", None)
            if not path:
                continue
            for ref_proc_idx, practice_proc_idx in path:
                ref_local = int(ref_proc_idx)
                practice_local = int(practice_proc_idx)
                if not (
                    0 <= ref_local < len(reference_local_indices)
                    and 0 <= practice_local < len(practice_local_indices)
                ):
                    continue
                pairs.append(
                    (
                        ordered_practice[practice_local_indices[practice_local]][0],
                        ordered_reference[reference_local_indices[ref_local]][0],
                    )
                )
        return pairs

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

    def _estimate_segment_end(
        self,
        practice_notes: list[NoteEvent],
        start_idx: int,
        reference_notes: list[NoteEvent],
    ) -> float:
        start_note = practice_notes[start_idx]
        seed_size = min(self.coarse_seed_size, len(reference_notes), len(practice_notes) - start_idx)
        if seed_size <= 1:
            return start_note.onset + max(reference_notes[-1].duration if reference_notes else 0.0, 1.0)

        end_seed_note = practice_notes[start_idx + seed_size - 1]
        p_seed_span = max(end_seed_note.onset - start_note.onset, 1.0)
        r_seed_span = max(reference_notes[seed_size - 1].onset - reference_notes[0].onset, 1.0)
        tempo_ratio = p_seed_span / r_seed_span

        reference_total_span = max(reference_notes[-1].onset - reference_notes[0].onset, 1.0)
        predicted_span = reference_total_span * tempo_ratio
        predicted_end = start_note.onset + predicted_span
        last_practice_end = max(note.onset + note.duration for note in practice_notes)
        return round(min(max(predicted_end, start_note.onset + 1.0), last_practice_end), 3)

    def _locally_sorted_with_indices(
        self, notes: list[NoteEvent]
    ) -> list[tuple[int, NoteEvent]]:
        return self._sorted_with_indices(notes=notes, window_ms=self.local_sort_window_ms)

    def _practice_sorted_with_indices(
        self, notes: list[NoteEvent]
    ) -> list[tuple[int, NoteEvent]]:
        return self._sorted_with_indices(notes=notes, window_ms=self.practice_sort_window_ms)

    def _sorted_with_indices(
        self,
        notes: list[NoteEvent],
        window_ms: float,
    ) -> list[tuple[int, NoteEvent]]:
        indexed = list(enumerate(notes))
        indexed.sort(key=lambda item: (item[1].onset, item[1].pitch))

        groups: list[list[tuple[int, NoteEvent]]] = []
        for item in indexed:
            if not groups:
                groups.append([item])
                continue
            group = groups[-1]
            if abs(item[1].onset - group[0][1].onset) <= window_ms:
                group.append(item)
            else:
                groups.append([item])

        flattened: list[tuple[int, NoteEvent]] = []
        for group in groups:
            flattened.extend(sorted(group, key=lambda entry: (entry[1].pitch, entry[1].onset)))
        return flattened

    def _reference_class(self, title: str | None) -> str:
        normalized = (title or "").lower()
        if "arp" in normalized:
            return "arp"
        if "scale" in normalized:
            return "scale"
        return "default"

    def _reference_cache_key(self, title: str | None, notes: list[NoteEvent]) -> tuple[str, int]:
        return ((title or "").strip().lower(), len(notes))

    def _coarse_align_by_measure_anchors(
        self,
        *,
        reference: ReferencePiece,
        sorted_practice_notes: list[NoteEvent],
        ref_class: str,
    ) -> list[SegmentBoundary]:
        starts = self._measure_starts_cache.get(
            self._reference_cache_key(reference.title, reference.notes),
            [],
        )
        if len(starts) < 2:
            return []
        reference_anchor_pitches = build_measure_anchor_pitches(reference.notes, starts)
        if len(reference_anchor_pitches) < 3:
            return []
        practice_anchor_pitches = [float(note.pitch) for note in sorted_practice_notes]
        if len(practice_anchor_pitches) < len(reference_anchor_pitches):
            return []

        anchor_threshold = self.anchor_thresholds.get(ref_class, self.anchor_thresholds["default"])
        candidates: list[SegmentBoundary] = []
        sa = subsequence_alignment([float(pitch) for pitch in reference_anchor_pitches], practice_anchor_pitches)
        for match in sa.kbest_matches(k=min(3, self.coarse_max_matches_per_reference)):
            if float(match.value) > anchor_threshold:
                continue
            segment = getattr(match, "segment", None)
            if not segment or len(segment) != 2:
                continue
            start_idx = max(0, min(int(segment[0]), len(sorted_practice_notes) - 1))
            end_idx = max(start_idx, min(int(segment[1]), len(sorted_practice_notes) - 1))
            start_note = sorted_practice_notes[start_idx]
            estimated_end = self._estimate_segment_end(sorted_practice_notes, start_idx, reference.notes)
            segment_end = sorted_practice_notes[end_idx].onset + sorted_practice_notes[end_idx].duration
            confidence = min(1.0, self._distance_to_confidence(float(match.value)) + 0.1)
            candidates.append(
                SegmentBoundary(
                    reference_id=reference.reference_id,
                    start_time=start_note.onset,
                    end_time=round(max(estimated_end, segment_end), 3),
                    confidence_score=round(confidence, 4),
                )
            )
        return candidates

    def _distance_to_confidence(self, distance: float) -> float:
        if not math.isfinite(distance):
            return 0.0
        return 1.0 / (1.0 + max(distance, 0.0))

"""Performance analysis orchestration for per-note and aggregate metrics."""

from __future__ import annotations

from statistics import fmean, median, pstdev

from app.schemas.note import AggregateStats, AlignedNote, MetricStatBundle, NoteEvent
from app.services.metrics import (
    build_reference_clusters,
    compute_dynamic_jerkiness,
    compute_error_cost,
    compute_expected_start_times,
    compute_match_counts,
    compute_tempo_evenness,
    compute_tempo_ratio_delta,
    compute_tempo_ratios_for_pairs,
    compute_togetherness_score,
)


class PerformanceAnalyzer:
    """Compute aligned-note analytics and aggregate summary metrics."""

    def __init__(
        self,
        chord_cluster_window_ms: float = 15.0,
        togetherness_window_ms: float = 50.0,
        timing_lookback_notes: int = 10,
    ):
        # Tight window for detecting genuine chords in the (quantized)
        # reference score -- see build_reference_clusters' docstring for why
        # this must stay much smaller than togetherness_window_ms below.
        self.chord_cluster_window_ms = chord_cluster_window_ms
        # Looser window for scoring a performance note's onset deviation from
        # its cluster's mean, tolerating human timing imprecision -- see
        # compute_togetherness_score's docstring.
        self.togetherness_window_ms = togetherness_window_ms
        self.timing_lookback_notes = timing_lookback_notes

    def calculate_note_metrics(
        self,
        practice_notes: list[NoteEvent],
        reference_notes: list[NoteEvent],
        alignment_map: list[tuple[int, int]],
        reference_title: str | None = None,
        reference_timing_metadata: dict[str, object] | None = None,
    ) -> list[AlignedNote]:
        """Produce per-note analytical payload from a fine alignment map."""
        if not practice_notes or not reference_notes or not alignment_map:
            return []

        valid_pairs = self._normalize_alignment_map(
            practice_notes=practice_notes,
            reference_notes=reference_notes,
            alignment_map=alignment_map,
        )
        if not valid_pairs:
            return []

        cluster_by_reference_idx = build_reference_clusters(
            reference_notes=reference_notes,
            cluster_window_ms=self.chord_cluster_window_ms,
        )
        ratios = compute_tempo_ratios_for_pairs(
            ordered_alignment_pairs=valid_pairs,
            practice_notes=practice_notes,
            reference_notes=reference_notes,
            lookback_notes=self.timing_lookback_notes,
        )
        expected_by_practice_idx = compute_expected_start_times(
            ordered_alignment_pairs=valid_pairs,
            practice_notes=practice_notes,
            reference_notes=reference_notes,
            ratios=ratios,
            reference_title=reference_title,
            reference_timing_metadata=reference_timing_metadata,
        )
        jerk_by_practice_idx = compute_dynamic_jerkiness(
            ordered_alignment_pairs=valid_pairs,
            practice_notes=practice_notes,
        )
        evenness = compute_tempo_evenness(ratios=ratios)
        tempo_ratio_delta = compute_tempo_ratio_delta(ratios=ratios)

        aligned: list[AlignedNote] = []
        for pos, (practice_idx, reference_idx) in enumerate(valid_pairs):
            practice_note = practice_notes[practice_idx]
            reference_note = reference_notes[reference_idx]
            local_tempo_ratio = ratios[pos] if pos < len(ratios) else 1.0

            expected_start_time = expected_by_practice_idx.get(practice_idx, practice_note.onset)
            signed_timing_error = practice_note.onset - expected_start_time
            # Signed (positive = played sharp/too-high, negative = played
            # flat/too-low) -- compute_error_cost below re-abs()es this, so
            # the magnitude-based error scoring is unaffected by the sign.
            pitch_mismatch_error = float(practice_note.pitch - reference_note.pitch)
            expected_duration = reference_note.duration * local_tempo_ratio
            duration_error = practice_note.duration - expected_duration
            dynamic_jerkiness = jerk_by_practice_idx.get(practice_idx, 0.0)
            tempo_evenness = evenness[pos] if pos < len(evenness) else 1.0
            note_tempo_ratio_delta = tempo_ratio_delta[pos] if pos < len(tempo_ratio_delta) else 0.0
            error_cost = compute_error_cost(
                signed_timing_error=signed_timing_error,
                pitch_mismatch_error=pitch_mismatch_error,
                duration_error=duration_error,
                reference_duration=expected_duration,
                dynamic_jerkiness=dynamic_jerkiness,
                tempo_evenness=tempo_evenness,
            )

            aligned.append(
                AlignedNote(
                    note_id=practice_note.note_id,
                    pitch=practice_note.pitch,
                    onset=practice_note.onset,
                    duration=practice_note.duration,
                    velocity=practice_note.velocity,
                    ref_note_index=reference_idx,
                    expected_start_time=round(expected_start_time, 6),
                    cluster_id=cluster_by_reference_idx.get(reference_idx),
                    signed_timing_error=round(signed_timing_error, 6),
                    pitch_mismatch_error=round(pitch_mismatch_error, 6),
                    duration_error=round(duration_error, 6),
                    dynamic_jerkiness=round(dynamic_jerkiness, 6),
                    tempo_evenness=round(tempo_evenness, 6),
                    tempo_ratio_delta=round(note_tempo_ratio_delta, 6),
                    error_cost=round(error_cost, 6),
                )
            )

        return sorted(aligned, key=lambda note: (note.onset, note.pitch))

    def aggregate_performance_stats(
        self,
        aligned_notes: list[AlignedNote],
        reference_notes: list[NoteEvent] | None = None,
    ) -> AggregateStats:
        """Roll up per-note analytics for practice/reference library summaries.

        ``reference_notes`` is optional: pass it for a single performance's
        own reference (single practice + segment/reference context) to get
        match-classification counts (matched/wrong/missed/extra) alongside
        the metrics. Pooled/historical aggregates across many practices
        should omit it -- there's no single reference note list a "missed"
        count could mean anything against once notes from many takes are
        pooled together.
        """
        if not aligned_notes:
            if reference_notes:
                match_counts = compute_match_counts([], reference_notes)
                return AggregateStats(
                    missed_count=int(match_counts.get("missed_count", 0)),
                    percent_right_notes=match_counts.get("percent_right_notes", 0.0),
                )
            return AggregateStats()

        note_count = float(len(aligned_notes))
        mean_error_cost = self._mean(note.error_cost for note in aligned_notes if note.error_cost is not None)
        accuracy = 100.0 * (1.0 - min(max(mean_error_cost, 0.0), 1.0))

        match_counts = compute_match_counts(aligned_notes, reference_notes) if reference_notes is not None else {}

        return AggregateStats(
            note_count=round(note_count, 3),
            accuracy_percent=round(accuracy, 3),
            notes_per_second=round(self._notes_per_second(aligned_notes), 3),
            alignment_cost=round(mean_error_cost, 6),
            average_error_cost=round(mean_error_cost, 6),
            avg_timing_error_ms=round(
                self._mean(abs(note.signed_timing_error) for note in aligned_notes if note.signed_timing_error is not None),
                6,
            ),
            avg_togetherness=round(
                compute_togetherness_score(aligned_notes=aligned_notes, cluster_window_ms=self.togetherness_window_ms),
                6,
            ),
            avg_dynamic_jerkiness=round(
                self._mean(note.dynamic_jerkiness for note in aligned_notes if note.dynamic_jerkiness is not None),
                6,
            ),
            avg_tempo_evenness=round(
                self._mean(note.tempo_evenness for note in aligned_notes if note.tempo_evenness is not None),
                6,
            ),
            matched_count=int(match_counts.get("matched_count", 0)),
            wrong_pitch_count=int(match_counts.get("wrong_pitch_count", 0)),
            missed_count=int(match_counts.get("missed_count", 0)),
            extra_count=int(match_counts.get("extra_count", 0)),
            percent_right_notes=match_counts.get("percent_right_notes", 0.0),
            timing_error_stats=self._stat_bundle(
                note.signed_timing_error for note in aligned_notes if note.signed_timing_error is not None
            ),
            pitch_error_stats=self._stat_bundle(
                note.pitch_mismatch_error for note in aligned_notes if note.pitch_mismatch_error is not None
            ),
            duration_error_stats=self._stat_bundle(
                note.duration_error for note in aligned_notes if note.duration_error is not None
            ),
            jerkiness_stats=self._stat_bundle(
                note.dynamic_jerkiness for note in aligned_notes if note.dynamic_jerkiness is not None
            ),
            tempo_evenness_stats=self._stat_bundle(
                note.tempo_evenness for note in aligned_notes if note.tempo_evenness is not None
            ),
            # Raw MIDI velocity, including unmatched/"extra" notes -- matches
            # the frontend's velocity histogram scope (all performance notes).
            velocity_stats=self._stat_bundle(note.velocity for note in aligned_notes),
            cluster_offset_stats=self._stat_bundle(self._cluster_onset_offsets(aligned_notes)),
        )

    @staticmethod
    def _cluster_onset_offsets(aligned_notes: list[AlignedNote]) -> list[float]:
        """Per-note onset offset from its chord cluster's centroid onset.

        Only notes with a cluster_id are eligible (aligner only assigns one
        to matched notes -- see calculate_note_metrics above), and only
        clusters with 2+ notes have a meaningful centroid. cluster_id is only
        unique within the segment it came from, so grouping keys on
        (segment_id, cluster_id) to avoid merging unrelated chords from
        different segments when notes are pooled across a practice/reference.
        """
        grouped: dict[tuple[str | None, int], list[AlignedNote]] = {}
        for note in aligned_notes:
            if note.cluster_id is None:
                continue
            grouped.setdefault((note.segment_id, note.cluster_id), []).append(note)

        offsets: list[float] = []
        for group in grouped.values():
            if len(group) < 2:
                continue
            centroid = fmean(note.onset for note in group)
            offsets.extend(note.onset - centroid for note in group)
        return offsets

    @staticmethod
    def _stat_bundle(values) -> MetricStatBundle:
        values_list = list(values)
        if not values_list:
            return MetricStatBundle()
        return MetricStatBundle(
            mean=round(fmean(values_list), 6),
            median=round(median(values_list), 6),
            stdev=round(pstdev(values_list), 6),
            min=round(min(values_list), 6),
            max=round(max(values_list), 6),
        )

    def _normalize_alignment_map(
        self,
        practice_notes: list[NoteEvent],
        reference_notes: list[NoteEvent],
        alignment_map: list[tuple[int, int]],
    ) -> list[tuple[int, int]]:
        seen_practice: set[int] = set()
        seen_reference: set[int] = set()
        valid: list[tuple[int, int]] = []

        for practice_idx, reference_idx in alignment_map:
            if practice_idx in seen_practice or reference_idx in seen_reference:
                continue
            if practice_idx < 0 or practice_idx >= len(practice_notes):
                continue
            if reference_idx < 0 or reference_idx >= len(reference_notes):
                continue
            seen_practice.add(practice_idx)
            seen_reference.add(reference_idx)
            valid.append((practice_idx, reference_idx))

        return sorted(
            valid,
            key=lambda pair: (
                reference_notes[pair[1]].onset,
                practice_notes[pair[0]].onset,
                practice_notes[pair[0]].pitch,
            ),
        )

    @staticmethod
    def _mean(values) -> float:
        values_list = list(values)
        if not values_list:
            return 0.0
        return float(fmean(values_list))

    @staticmethod
    def _notes_per_second(aligned_notes: list[AlignedNote]) -> float:
        """Sum each segment's own note count and onset span, then divide.

        Note onsets are only meaningful relative to the recording they came
        from -- a segment's onsets are positions within its practice's MIDI
        file. Taking one min/max range over notes pooled from several
        segments (e.g. a whole practice) or several practices (a reference's
        pooled history) collapses distinct, non-overlapping timelines into a
        single bogus span, understating the true elapsed playing time.
        Grouping by segment_id first and summing each segment's own span
        avoids that.
        """
        by_segment: dict[str | None, list[AlignedNote]] = {}
        for note in aligned_notes:
            by_segment.setdefault(note.segment_id, []).append(note)

        total_notes = 0
        total_timeline_ms = 0.0
        for notes in by_segment.values():
            total_notes += len(notes)
            durations = [(note.onset + note.duration) for note in notes]
            total_timeline_ms += max(max(durations) - min(note.onset for note in notes), 1.0)

        if total_timeline_ms <= 0.0:
            return 0.0
        return total_notes / (total_timeline_ms / 1000.0)


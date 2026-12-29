"""Performance analysis orchestration for per-note and aggregate metrics."""

from __future__ import annotations

from collections.abc import Collection, Hashable, Mapping
from dataclasses import dataclass, field
from statistics import fmean, median, pstdev

from app.schemas.note import AggregateStats, AlignedNote, MetricStatBundle, NoteEvent
from app.services.chord_timing import measure_chord_timing
from app.services.dynamics_curve import fit_velocity_deviations
from app.services.metrics import (
    build_reference_clusters,
    compute_error_cost,
    compute_match_counts,
    compute_togetherness_score,
)
from app.services.tempo_curve import fit_tempo_curve

# AggregateStats integer count fields: computed per segment by
# compute_match_counts and summed when segments are pooled.
_COUNT_FIELDS = (
    "matched_count",
    "wrong_pitch_count",
    "missed_count",
    "extra_count",
    "ornament_note_count",
    "reference_note_count",
    "attempted_reference_note_count",
    "unplayed_count",
)


# AggregateStats fields measured on a take as a whole. They cannot be rebuilt
# from its notes, so whoever recomputes a segment's stats must carry them over.
TAKE_LEVEL_FIELDS = ("pause_count", "tempo_variation_percent", "hand_gap_ms", "hand_lag_ms")


@dataclass(frozen=True)
class ReferenceLayout:
    """What only a score (or a synthesized drill) knows, by reference index."""

    voices: Mapping[int, Hashable] = field(default_factory=dict)
    staves: Mapping[int, int] = field(default_factory=dict)
    arpeggiated: Collection[int] = frozenset()


class PerformanceAnalyzer:
    """Compute aligned-note analytics and aggregate summary metrics."""

    def __init__(
        self,
        chord_cluster_window_ms: float = 15.0,
        togetherness_window_ms: float = 50.0,
    ):
        # Tight window for detecting genuine chords in the (quantized)
        # reference score -- see build_reference_clusters' docstring for why
        # this must stay much smaller than togetherness_window_ms below.
        self.chord_cluster_window_ms = chord_cluster_window_ms
        # Looser window for scoring a performance note's onset deviation from
        # its cluster's mean, tolerating human timing imprecision -- see
        # compute_togetherness_score's docstring.
        self.togetherness_window_ms = togetherness_window_ms

    def calculate_note_metrics(
        self,
        practice_notes: list[NoteEvent],
        reference_notes: list[NoteEvent],
        alignment_map: list[tuple[int, int]],
        reference_title: str | None = None,
        reference_timing_metadata: dict[str, object] | None = None,
        segment_start: float | None = None,
        segment_end: float | None = None,
        ornament_map: Mapping[int, int] | None = None,
        timing_summary: dict[str, float | None] | None = None,
        layout: ReferenceLayout | None = None,
    ) -> list[AlignedNote]:
        """Produce per-note analytical payload from a fine alignment map.

        With ``segment_start``/``segment_end`` given, every practice note whose
        onset lies in ``[segment_start, segment_end]`` but is not in the
        alignment map is also returned as an "extra" note: ``ref_note_index``
        and every metric field are ``None``. Without them only matched notes
        are returned. ``ornament_map`` (practice index to reference index)
        marks which of them belong to a written ornament.

        ``timing_summary``, if given, receives the ``TAKE_LEVEL_FIELDS`` of
        ``AggregateStats``. ``layout`` adds the score's voices, hands and
        written arpeggios; without it, lines are told apart by register and the
        gap between the hands is not measured. ``reference_title`` and
        ``reference_timing_metadata`` are accepted for the callers' sake; the
        tempo curve needs neither.
        """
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
        layout = layout or ReferenceLayout()
        ornament_starts = self._ornament_starts(valid_pairs, practice_notes, ornament_map or {})
        ornament_ends = self._ornament_ends(valid_pairs, practice_notes, ornament_map or {})
        curve = fit_tempo_curve(
            valid_pairs,
            practice_notes,
            reference_notes,
            onset_overrides=ornament_starts,
            chord_window_ms=self.chord_cluster_window_ms,
        )
        chords = measure_chord_timing(
            valid_pairs,
            practice_notes,
            reference_notes,
            cluster_by_reference_idx,
            onset_overrides=ornament_starts,
            staves=layout.staves,
            arpeggiated=layout.arpeggiated,
        )
        velocity_deviations = fit_velocity_deviations(valid_pairs, practice_notes, reference_notes, layout.voices)
        if timing_summary is not None:
            timing_summary["pause_count"] = curve.pause_count
            timing_summary["tempo_variation_percent"] = round(curve.tempo_variation_percent, 3)
            gaps = chords.hand_gaps
            timing_summary["hand_gap_ms"] = round(median(map(abs, gaps)), 3) if gaps else None
            timing_summary["hand_lag_ms"] = round(median(gaps), 3) if gaps else None

        aligned: list[AlignedNote] = []
        for practice_idx, reference_idx in valid_pairs:
            practice_note = practice_notes[practice_idx]
            reference_note = reference_notes[reference_idx]

            expected_start_time = curve.expected_onset[practice_idx]
            signed_timing_error = curve.timing_error[practice_idx]
            # Signed (positive = played sharp/too-high, negative = played
            # flat/too-low) -- compute_error_cost below re-abs()es this, so
            # the magnitude-based error scoring is unaffected by the sign.
            pitch_mismatch_error = float(practice_note.pitch - reference_note.pitch)
            expected_duration = reference_note.duration * curve.local_tempo[practice_idx]
            # A trill lasts from its first attack to the release of its last.
            played_from = ornament_starts.get(practice_idx, practice_note.onset)
            played_until = ornament_ends.get(practice_idx, practice_note.onset + practice_note.duration)
            duration_error = (played_until - played_from) - expected_duration
            # None = nothing to compare the note with: not measured. Stored as
            # None; compute_error_cost counts it as no error at the usual weight.
            velocity_deviation = velocity_deviations.get(practice_idx)
            dynamic_jerkiness = None if velocity_deviation is None else abs(velocity_deviation) / 127.0
            step_deviation = curve.step_deviation.get(practice_idx)
            tempo_evenness = None if step_deviation is None else 1.0 - min(abs(step_deviation), 1.0)
            chord_offset = chords.offsets.get(practice_idx)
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
                    dynamic_jerkiness=_rounded(dynamic_jerkiness),
                    velocity_deviation=_rounded(velocity_deviation),
                    tempo_evenness=_rounded(tempo_evenness),
                    tempo_ratio_delta=_rounded(step_deviation),
                    chord_offset=_rounded(chord_offset),
                    error_cost=round(error_cost, 6),
                )
            )

        if segment_start is not None and segment_end is not None:
            matched_practice_indices = {practice_idx for practice_idx, _ in valid_pairs}
            for practice_idx, practice_note in enumerate(practice_notes):
                if practice_idx in matched_practice_indices:
                    continue
                if not (segment_start <= practice_note.onset <= segment_end):
                    continue
                aligned.append(
                    AlignedNote(
                        note_id=practice_note.note_id,
                        pitch=practice_note.pitch,
                        onset=practice_note.onset,
                        duration=practice_note.duration,
                        velocity=practice_note.velocity,
                        ornament_ref_note_index=(ornament_map or {}).get(practice_idx),
                    )
                )

        return sorted(aligned, key=lambda note: (note.onset, note.pitch))

    def aggregate_performance_stats(
        self,
        aligned_notes: list[AlignedNote],
        reference_notes: list[NoteEvent] | None = None,
        segment_stats: list[AggregateStats] | None = None,
    ) -> AggregateStats:
        """Roll up per-note analytics for practice/reference library summaries.

        ``reference_notes``: pass it for a single performance (one segment)
        against its own reference to get match-classification counts
        (matched/wrong/missed/extra/unplayed), coverage, and accuracy:

            accuracy = 100 * matched_count
                       / (attempted_reference_note_count + extra_count)

        Accuracy is about the notes alone; how well they were played (timing,
        duration, dynamics, evenness) is ``execution_score_percent``.

        ``segment_stats``: for pooled aggregates (a whole practice, or every
        take of a reference) pass the per-segment stats instead. There's no
        single reference note list a "missed" count could mean anything
        against once notes from many takes are pooled, so the counts are
        summed from the segments, accuracy is the segments' accuracy weighted
        by ``attempted_reference_note_count + extra_count``, and coverage is
        weighted by ``reference_note_count``. With neither, the counts,
        coverage and accuracy stay 0.

        ``execution_score_percent`` is always 100 * (1 - mean error_cost)
        over the matched notes in ``aligned_notes``. Every per-metric mean
        and stat bundle skips ``None`` values, so extra notes (all metrics
        ``None``) only count towards ``note_count``, ``notes_per_second`` and
        ``velocity_stats``.
        """
        if not aligned_notes:
            if reference_notes:
                match_counts = compute_match_counts([], reference_notes)
                return AggregateStats(**self._count_fields(match_counts))
            if segment_stats:
                return AggregateStats(**self._pooled_count_fields(segment_stats))
            return AggregateStats()

        note_count = float(len(aligned_notes))
        error_costs = [note.error_cost for note in aligned_notes if note.error_cost is not None]
        mean_error_cost = self._mean(error_costs)
        execution_score = 100.0 * (1.0 - min(max(mean_error_cost, 0.0), 1.0)) if error_costs else 0.0

        if reference_notes is not None:
            match_counts = compute_match_counts(aligned_notes, reference_notes)
            count_fields = self._count_fields(match_counts)
            denominator = count_fields["attempted_reference_note_count"] + count_fields["extra_count"]
            accuracy = 100.0 * count_fields["matched_count"] / denominator if denominator else 0.0
        elif segment_stats:
            count_fields = self._pooled_count_fields(segment_stats)
            accuracy = count_fields.pop("accuracy_percent")
        else:
            count_fields = {}
            accuracy = 0.0

        return AggregateStats(
            note_count=round(note_count, 3),
            accuracy_percent=round(accuracy, 3),
            execution_score_percent=round(execution_score, 3),
            notes_per_second=round(self._notes_per_second(aligned_notes), 3),
            alignment_cost=round(mean_error_cost, 6),
            average_error_cost=round(mean_error_cost, 6),
            **count_fields,
            avg_timing_error_ms=round(
                self._mean(abs(note.signed_timing_error) for note in aligned_notes if note.signed_timing_error is not None),
                6,
            ),
            avg_togetherness=_rounded(
                compute_togetherness_score(aligned_notes=aligned_notes, cluster_window_ms=self.togetherness_window_ms)
            ),
            avg_dynamic_jerkiness=round(
                self._mean(note.dynamic_jerkiness for note in aligned_notes if note.dynamic_jerkiness is not None),
                6,
            ),
            avg_tempo_evenness=round(
                self._mean(note.tempo_evenness for note in aligned_notes if note.tempo_evenness is not None),
                6,
            ),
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
            velocity_deviation_stats=self._stat_bundle(
                note.velocity_deviation for note in aligned_notes if note.velocity_deviation is not None
            ),
            # Raw MIDI velocity, including unmatched/"extra" notes -- matches
            # the frontend's velocity histogram scope (all performance notes).
            velocity_stats=self._stat_bundle(note.velocity for note in aligned_notes),
            cluster_offset_stats=self._stat_bundle(
                note.chord_offset for note in aligned_notes if note.chord_offset is not None
            ),
        )

    @staticmethod
    def _ornament_starts(
        pairs: list[tuple[int, int]], practice_notes: list[NoteEvent], ornament_map: Mapping[int, int]
    ) -> dict[int, float]:
        """First attack of each ornament, keyed by its matched practice note.

        A trill often begins on the upper note, so the note paired with the
        written pitch may be its second attack.
        """
        first_by_ref: dict[int, float] = {}
        for practice_idx, ref_idx in ornament_map.items():
            onset = practice_notes[practice_idx].onset
            first_by_ref[ref_idx] = min(onset, first_by_ref.get(ref_idx, onset))
        return {
            practice_idx: min(practice_notes[practice_idx].onset, first_by_ref[ref_idx])
            for practice_idx, ref_idx in pairs
            if ref_idx in first_by_ref
        }

    @staticmethod
    def _ornament_ends(
        pairs: list[tuple[int, int]], practice_notes: list[NoteEvent], ornament_map: Mapping[int, int]
    ) -> dict[int, float]:
        """Release of each ornament's last attack, keyed by its matched practice note."""
        last_by_ref: dict[int, float] = {}
        for practice_idx, ref_idx in ornament_map.items():
            end = practice_notes[practice_idx].onset + practice_notes[practice_idx].duration
            last_by_ref[ref_idx] = max(end, last_by_ref.get(ref_idx, end))
        return {
            practice_idx: max(practice_notes[practice_idx].onset + practice_notes[practice_idx].duration, last_by_ref[ref_idx])
            for practice_idx, ref_idx in pairs
            if ref_idx in last_by_ref
        }

    @staticmethod
    def _count_fields(match_counts: dict[str, float]) -> dict[str, float | int]:
        """AggregateStats count/coverage fields from compute_match_counts' output."""
        fields: dict[str, float | int] = {key: int(match_counts.get(key, 0)) for key in _COUNT_FIELDS}
        fields["percent_right_notes"] = match_counts.get("percent_right_notes", 0.0)
        fields["coverage_percent"] = match_counts.get("coverage_percent", 0.0)
        return fields

    @staticmethod
    def _pooled_count_fields(segment_stats: list[AggregateStats]) -> dict[str, float | int]:
        """Summed counts plus weighted accuracy/coverage across segments.

        Returns ``accuracy_percent`` too; callers that build the full stats
        from notes pop it out.
        """
        fields: dict[str, float | int] = {
            key: sum(int(getattr(stats, key)) for stats in segment_stats) for key in _COUNT_FIELDS
        }

        accuracy_weight = 0
        accuracy_total = 0.0
        coverage_weight = 0
        coverage_total = 0.0
        for stats in segment_stats:
            weight = stats.attempted_reference_note_count + stats.extra_count
            accuracy_weight += weight
            accuracy_total += stats.accuracy_percent * weight
            coverage_weight += stats.reference_note_count
            coverage_total += stats.coverage_percent * stats.reference_note_count
        fields["accuracy_percent"] = round(accuracy_total / accuracy_weight, 3) if accuracy_weight else 0.0
        fields["coverage_percent"] = round(coverage_total / coverage_weight, 3) if coverage_weight else 0.0
        return fields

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



def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 6)

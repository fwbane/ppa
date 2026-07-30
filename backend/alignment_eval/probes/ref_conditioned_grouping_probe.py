"""Probe: does reference-conditioned performance grouping actually help?

Tests option 1 from ``trill_alignment_investigation.md`` without building the
two-pass architecture, by running three grouping strategies through the real
``glocal_align`` / ``assign_notes_for_chord_pair`` path and comparing how many
correct-pitch note pairs each recovers:

* ``baseline``  -- today's ``group_performance_chords`` (timing only).
* ``bootstrap`` -- the actual proposed two-pass: group with baseline, take the
  chord-level time map from that alignment, re-group conditioned on the
  reference's own chord cardinality at each mapped position, re-align.
* ``oracle``    -- cardinality taken from the *persisted* alignment's
  ``mapped_ref_note_index`` instead of a bootstrap time map. Not implementable
  in production; it bounds what a perfect pass-1 could ever deliver, so if
  ``oracle`` shows no gain the whole direction is dead regardless of how good
  the bootstrap is made.

Headline metric is correct-pitch note pairs, which needs no ground-truth
labelling: a pair whose performance pitch equals its reference pitch is a real
recovered note either way.

Run: uv run --extra dev python alignment_eval/probes/ref_conditioned_grouping_probe.py
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.alignment.chord_alignment import (  # noqa: E402
    chord_distance,
    glocal_align,
    interpolate_time_map,
)
from app.alignment.chord_grouping import (  # noqa: E402
    NoteChord,
    group_reference_chords,
    group_performance_chords,
)
from app.alignment.dtw_aligner import DTWSequenceAligner  # noqa: E402
from app.alignment.note_assignment import assign_notes_for_chord_pair  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.midi_processor import MidiProcessor  # noqa: E402

DEFAULT_DB = BACKEND_ROOT / "backend.db"
DEFAULT_REFERENCE_DIR = BACKEND_ROOT.parent / "data" / "reference"


# --------------------------------------------------------------------------
# grouping under test
# --------------------------------------------------------------------------


def group_performance_chords_ref_conditioned(
    notes: list[NoteEvent],
    expected_cardinality: list[int],
    max_adjacent_gap_ms: float = 70.0,
    max_span_ms: float = 350.0,
    enforce_size_cap: bool = True,
) -> list[NoteChord]:
    """``group_performance_chords`` gated by the reference's chord cardinality.

    ``expected_cardinality[i]`` is how many notes the reference expects to
    sound simultaneously at ``notes[i]``'s mapped position. A note may only
    join a group when the reference expects a genuine chord there -- so a
    region the reference states is a run of single notes can no longer be
    merged into chords no matter how tight its timing is.

    ``enforce_size_cap`` additionally stops a group at the expected size. That
    is the stricter reading of "use the reference's cardinality", but it makes
    the grouping brittle to a mis-mapped anchor and to extra played notes, so
    the probe measures both readings.
    """
    ordered = sorted(enumerate(notes), key=lambda item: (item[1].onset, item[1].pitch))
    if not ordered:
        return []

    chords: list[NoteChord] = []
    group: list[tuple[int, NoteEvent]] = [ordered[0]]
    group_pitches: set[int] = {ordered[0][1].pitch}
    group_start_onset = ordered[0][1].onset
    anchor_index = ordered[0][0]

    for idx, note in ordered[1:]:
        expected = expected_cardinality[anchor_index]
        blocked_by_reference = expected <= 1 or (enforce_size_cap and len(group) >= expected)
        would_repeat = note.pitch in group_pitches
        would_exceed_adjacent_gap = (note.onset - group[-1][1].onset) > max_adjacent_gap_ms
        would_exceed_span = (note.onset - group_start_onset) > max_span_ms
        if blocked_by_reference or would_repeat or would_exceed_adjacent_gap or would_exceed_span:
            chords.append(_chord_from_group(group))
            group = [(idx, note)]
            group_pitches = {note.pitch}
            group_start_onset = note.onset
            anchor_index = idx
            continue
        group.append((idx, note))
        group_pitches.add(note.pitch)

    chords.append(_chord_from_group(group))
    return chords


def _chord_from_group(group: list[tuple[int, NoteEvent]]) -> NoteChord:
    return NoteChord(
        pitches=frozenset(note.pitch for _, note in group),
        onset=min(note.onset for _, note in group),
        note_indices=tuple(idx for idx, _ in group),
    )


# --------------------------------------------------------------------------
# harness
# --------------------------------------------------------------------------


@dataclass
class Outcome:
    chord_events: int
    multi_note_events: int
    matched_chord_pairs: int
    mean_similarity: float
    note_pairs: int
    correct_pitch_pairs: int
    # Mean |practice onset - mapped reference time| over matched pairs. Proxy
    # for time-map accuracy, which is the only thing grouping actually feeds
    # into the note-level pairing (see note_assignment module docstring).
    mean_timing_residual_ms: float

    @property
    def multi_note_percent(self) -> float:
        return 100.0 * self.multi_note_events / self.chord_events if self.chord_events else 0.0


def _align(
    aligner: DTWSequenceAligner,
    reference_chords: list[NoteChord],
    practice_chords: list[NoteChord],
):
    return glocal_align(
        [chord.pitches for chord in reference_chords],
        [chord.pitches for chord in practice_chords],
        distance_fn=chord_distance,
        gap_open=aligner.gap_open,
        gap_extend=aligner.gap_extend,
        match_bonus=aligner.match_bonus,
        mismatch_penalty=aligner.mismatch_penalty,
    )


def _evaluate(
    aligner: DTWSequenceAligner,
    reference_notes: list[NoteEvent],
    reference_chords: list[NoteChord],
    practice_notes: list[NoteEvent],
    practice_chords: list[NoteChord],
) -> tuple[Outcome | None, dict[int, float]]:
    """Score one grouping. Also returns the chord-level time map it produced."""
    match = _align(aligner, reference_chords, practice_chords)
    if match is None or not match.pairs:
        return None, {}

    mean_similarity = sum(
        1.0 - chord_distance(reference_chords[r].pitches, practice_chords[p].pitches)
        for r, p in match.pairs
    ) / len(match.pairs)

    time_map = interpolate_time_map(
        match.pairs,
        [chord.onset for chord in reference_chords],
        [chord.onset for chord in practice_chords],
    )

    pairs: list[tuple[int, int]] = []
    mapped_time_by_pair: dict[tuple[int, int], float] = {}
    for ref_chord_idx, mapped_time in time_map.items():
        local_pairs = assign_notes_for_chord_pair(
            reference_chords[ref_chord_idx],
            reference_notes,
            practice_notes,
            mapped_time=mapped_time,
            window_ms=aligner.note_window_ms,
            max_pitch_distance=aligner.max_pitch_distance,
        )
        pairs.extend(local_pairs)
        for pair in local_pairs:
            mapped_time_by_pair.setdefault(pair, mapped_time)
    deduped = aligner._dedupe_pairs(pairs)  # noqa: SLF001 -- probe reuses production dedupe
    residuals = [
        abs(practice_notes[practice_idx].onset - mapped_time_by_pair[(practice_idx, ref_idx)])
        for practice_idx, ref_idx in deduped
        if (practice_idx, ref_idx) in mapped_time_by_pair
    ]
    correct = sum(
        1 for practice_idx, ref_idx in deduped
        if practice_notes[practice_idx].pitch == reference_notes[ref_idx].pitch
    )

    outcome = Outcome(
        chord_events=len(practice_chords),
        multi_note_events=sum(1 for c in practice_chords if len(c.note_indices) > 1),
        matched_chord_pairs=len(match.pairs),
        mean_similarity=mean_similarity,
        note_pairs=len(deduped),
        correct_pitch_pairs=correct,
        mean_timing_residual_ms=(sum(residuals) / len(residuals)) if residuals else 0.0,
    )
    return outcome, time_map


def _cardinality_from_time_map(
    practice_notes: list[NoteEvent],
    reference_chords: list[NoteChord],
    time_map: dict[int, float],
) -> list[int]:
    """Expected chord size per performance note, via nearest mapped ref chord."""
    if not time_map:
        return [1] * len(practice_notes)
    mapped = sorted((time, len(reference_chords[idx].note_indices)) for idx, time in time_map.items())
    times = [entry[0] for entry in mapped]
    sizes = [entry[1] for entry in mapped]

    import bisect

    expected: list[int] = []
    for note in practice_notes:
        pos = bisect.bisect_left(times, note.onset)
        candidates = []
        if pos < len(times):
            candidates.append((abs(times[pos] - note.onset), sizes[pos]))
        if pos > 0:
            candidates.append((abs(times[pos - 1] - note.onset), sizes[pos - 1]))
        expected.append(min(candidates)[1] if candidates else 1)
    return expected


def _cardinality_from_persisted(
    practice_notes: list[NoteEvent],
    reference_chords: list[NoteChord],
    mapping: dict[tuple[float, int], int | None],
) -> list[int]:
    """Oracle: expected chord size from the persisted alignment's ref indices."""
    size_by_ref_note: dict[int, int] = {}
    for chord in reference_chords:
        for ref_idx in chord.note_indices:
            size_by_ref_note[ref_idx] = len(chord.note_indices)

    expected: list[int] = []
    for note in practice_notes:
        ref_idx = mapping.get((round(note.onset, 3), note.pitch))
        expected.append(size_by_ref_note.get(ref_idx, 1) if ref_idx is not None else 1)
    return expected


def run(db_path: Path, reference_dir: Path, reference_title: str) -> None:
    con = sqlite3.connect(db_path)
    reference_row = con.execute(
        "select id, filename, title from reference_pieces where title = ?", (reference_title,)
    ).fetchone()
    if reference_row is None:
        raise SystemExit(f"reference {reference_title!r} not found in {db_path}")
    reference_id, reference_filename, title = reference_row

    reference_notes = MidiProcessor(str(reference_dir / reference_filename)).extract_notes()
    reference_chords = group_reference_chords(reference_notes)
    aligner = DTWSequenceAligner()

    ref_multi = sum(1 for c in reference_chords if len(c.note_indices) > 1)
    print(f"reference {title}: {len(reference_chords)} chord-events, "
          f"{ref_multi} multi-note ({100.0 * ref_multi / len(reference_chords):.1f}%)\n")

    segments = con.execute(
        """select s.id, p.audio_url, s.start_time, s.end_time, p.filename
           from segments s join practice_sessions p on p.id = s.practice_id
           where s.reference_id = ? order by p.filename, s.start_time""",
        (reference_id,),
    ).fetchall()

    header = (f"{'take':<26} {'strategy':<12} {'events':>7} {'multi%':>7} "
              f"{'meanSim':>8} {'residMs':>8} {'notePairs':>10} {'correct':>8} {'vs base':>8}")
    print(header)
    print("-" * len(header))

    strategy_names = ("baseline", "boot+cap", "boot-gate", "oracle+cap", "oracle-gate")
    totals: dict[str, list[int]] = {name: [] for name in strategy_names}

    for segment_id, midi_path, start_ms, end_ms, filename in segments:
        practice_notes = [
            note for note in MidiProcessor(midi_path).extract_notes()
            if start_ms <= note.onset <= end_ms
        ]
        if not practice_notes:
            continue

        mapping = {
            (round(onset, 3), pitch): ref_idx
            for onset, pitch, ref_idx in con.execute(
                "select onset, pitch, mapped_ref_note_index from performance_notes where segment_id = ?",
                (segment_id,),
            )
        }

        baseline_chords = group_performance_chords(
            practice_notes,
            max_adjacent_gap_ms=aligner.performance_chord_adjacent_gap_ms,
            max_span_ms=aligner.performance_chord_span_ms,
        )
        baseline, baseline_time_map = _evaluate(
            aligner, reference_notes, reference_chords, practice_notes, baseline_chords
        )
        if baseline is None:
            print(f"{filename:<26} {'baseline':<10} {'no match':>7}")
            continue

        bootstrap_cardinality = _cardinality_from_time_map(
            practice_notes, reference_chords, baseline_time_map
        )
        oracle_cardinality = _cardinality_from_persisted(practice_notes, reference_chords, mapping)
        strategies: list[tuple[str, list[int], bool]] = [
            ("boot+cap", bootstrap_cardinality, True),
            ("boot-gate", bootstrap_cardinality, False),
            ("oracle+cap", oracle_cardinality, True),
            ("oracle-gate", oracle_cardinality, False),
        ]

        label = f"{filename[:22]}@{start_ms / 1000:.0f}"
        print(f"{label:<26} {'baseline':<12} {baseline.chord_events:>7} "
              f"{baseline.multi_note_percent:>6.1f}% {baseline.mean_similarity:>8.3f} "
              f"{baseline.mean_timing_residual_ms:>8.1f} "
              f"{baseline.note_pairs:>10} {baseline.correct_pitch_pairs:>8} {'--':>8}")
        totals["baseline"].append(baseline.correct_pitch_pairs)

        for name, cardinality, enforce_cap in strategies:
            chords = group_performance_chords_ref_conditioned(
                practice_notes,
                cardinality,
                max_adjacent_gap_ms=aligner.performance_chord_adjacent_gap_ms,
                max_span_ms=aligner.performance_chord_span_ms,
                enforce_size_cap=enforce_cap,
            )
            outcome, _ = _evaluate(
                aligner, reference_notes, reference_chords, practice_notes, chords
            )
            if outcome is None:
                print(f"{'':<26} {name:<10} {'no match':>7}")
                totals[name].append(0)
                continue
            delta = outcome.correct_pitch_pairs - baseline.correct_pitch_pairs
            print(f"{'':<26} {name:<12} {outcome.chord_events:>7} "
                  f"{outcome.multi_note_percent:>6.1f}% {outcome.mean_similarity:>8.3f} "
                  f"{outcome.mean_timing_residual_ms:>8.1f} "
                  f"{outcome.note_pairs:>10} {outcome.correct_pitch_pairs:>8} {delta:>+8}")
            totals[name].append(outcome.correct_pitch_pairs)
        print()

    print("=" * len(header))
    base_total = sum(totals["baseline"])
    for name in strategy_names:
        total = sum(totals[name])
        delta = "" if name == "baseline" else f"   {total - base_total:+d}  ({100.0 * (total - base_total) / base_total:+.1f}%)"
        print(f"total correct-pitch note pairs, {name:<12} {total:>7}{delta}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument("--reference-title", default="bach_wtc1_Prelude10")
    args = parser.parse_args()
    run(args.db, args.reference_dir, args.reference_title)


if __name__ == "__main__":
    main()

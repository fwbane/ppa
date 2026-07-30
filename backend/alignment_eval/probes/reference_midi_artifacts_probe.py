"""Probe: do reference-MIDI re-articulation artifacts explain the option-1 -4%?

A tie in the score is often rendered in MIDI as two note events, the second
starting the instant the first ends. Example found by inspection in
``bach_wtc2_Prelude7`` at 17.23s::

    pitch 75 (D#5): onset=15957.5 dur=1276.6 end=17234.0
                    onset=17234.0 dur= 638.3 end=17872.3   gap = -0.0ms

If that is a tie, the second event is a *phantom*: no performance will ever
contain a key press for it, so it can never be legitimately paired. MIDI alone
cannot tell a tie from a genuinely repeated note -- both render as zero-gap
same-pitch adjacency -- so this probe uses the **performances as the arbiter**:
a candidate that no take ever attacks is almost certainly a tie artifact.

Why this matters for the -4%: ``correct-pitch pair`` counts any pair whose
performance pitch equals its reference pitch. Where two same-pitch reference
notes sit adjacent, a *looser* time map can pair a performance note with the
wrong instance and still collect pitch credit. Baseline's map is looser
(residual ~21ms vs ~10ms), so some of its apparent advantage may be spurious
credit rather than real recovery. This probe re-measures the delta under
metrics that cannot be earned that way.

Run: uv run --extra dev python alignment_eval/probes/reference_midi_artifacts_probe.py
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from alignment_eval.metrics import monotonicity, reference_coverage  # noqa: E402
from alignment_eval.probes.ref_conditioned_grouping_probe import (  # noqa: E402
    group_performance_chords_ref_conditioned,
)
from app.alignment.chord_alignment import (  # noqa: E402
    chord_distance,
    glocal_align,
    interpolate_time_map,
)
from app.alignment.chord_grouping import group_performance_chords, group_reference_chords  # noqa: E402
from app.alignment.dtw_aligner import DTWSequenceAligner  # noqa: E402
from app.alignment.note_assignment import assign_notes_for_chord_pair  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.midi_processor import MidiProcessor  # noqa: E402

DEFAULT_DB = BACKEND_ROOT / "backend.db"
DEFAULT_REFERENCE_DIR = BACKEND_ROOT.parent / "data" / "reference"

# A same-pitch adjacency this tight is one MIDI event boundary -- indistinguishable
# between "tie written as two events" and "genuinely repeated note".
ADJACENCY_TOLERANCE_MS = 5.0
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def note_name(pitch: int) -> str:
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}"


@dataclass
class Candidate:
    """A zero-gap same-pitch reference adjacency: possible tie artifact."""

    first_index: int
    second_index: int
    pitch: int
    onset: float
    gap_ms: float


def find_adjacency_candidates(
    notes: list[NoteEvent], tolerance_ms: float = ADJACENCY_TOLERANCE_MS
) -> list[Candidate]:
    by_pitch: dict[int, list[int]] = defaultdict(list)
    for index, note in enumerate(notes):
        by_pitch[note.pitch].append(index)

    candidates: list[Candidate] = []
    for pitch, indices in by_pitch.items():
        indices.sort(key=lambda i: notes[i].onset)
        for first, second in zip(indices, indices[1:]):
            gap = notes[second].onset - (notes[first].onset + notes[first].duration)
            if abs(gap) <= tolerance_ms:
                candidates.append(
                    Candidate(first, second, pitch, notes[second].onset, gap)
                )
    return sorted(candidates, key=lambda c: c.onset)


def scan_library(con: sqlite3.Connection, reference_dir: Path) -> None:
    rows = con.execute("select title, filename from reference_pieces order by title").fetchall()
    print("=" * 80)
    print("1. ZERO-GAP SAME-PITCH ADJACENCIES ACROSS THE REFERENCE LIBRARY")
    print("=" * 80)
    print("Tie-written-as-two-events and genuinely-repeated-note are")
    print("indistinguishable in MIDI. This is the population of ambiguous cases.\n")
    print(f"{'reference':<34} {'notes':>7} {'candidates':>11} {'% of notes':>11}")

    total_notes = total_candidates = 0
    worst: list[tuple[float, str, int, int]] = []
    for title, filename in rows:
        if not filename:
            continue
        try:
            notes = MidiProcessor(str(reference_dir / filename)).extract_notes()
        except Exception:  # noqa: BLE001
            continue
        candidates = find_adjacency_candidates(notes)
        total_notes += len(notes)
        total_candidates += len(candidates)
        share = 100.0 * len(candidates) / len(notes) if notes else 0.0
        worst.append((share, title, len(notes), len(candidates)))

    for share, title, note_count, candidate_count in sorted(worst, reverse=True)[:15]:
        print(f"{title:<34} {note_count:>7} {candidate_count:>11} {share:>10.1f}%")
    print(f"\n{'TOTAL':<34} {total_notes:>7} {total_candidates:>11} "
          f"{100.0 * total_candidates / total_notes:>10.1f}%")


def show_prelude7_example(reference_dir: Path) -> None:
    print()
    print("=" * 80)
    print("2. THE REPORTED CASE: bach_wtc2_Prelude7 @ 17.23s")
    print("=" * 80)
    notes = MidiProcessor(str(reference_dir / "bach_wtc2_Prelude7.mid")).extract_notes()
    for candidate in find_adjacency_candidates(notes):
        if 17000 <= candidate.onset <= 17500:
            first, second = notes[candidate.first_index], notes[candidate.second_index]
            print(f"  {note_name(candidate.pitch)} (pitch {candidate.pitch})  gap {candidate.gap_ms:+.1f}ms")
            print(f"    first : onset={first.onset:9.1f} dur={first.duration:7.1f} "
                  f"end={first.onset + first.duration:9.1f}  (ref#{candidate.first_index})")
            print(f"    second: onset={second.onset:9.1f} dur={second.duration:7.1f} "
                  f"end={second.onset + second.duration:9.1f}  (ref#{candidate.second_index})")


# --------------------------------------------------------------------------
# performances as arbiter + robust re-measurement
# --------------------------------------------------------------------------


def _pairs_for_grouping(
    aligner: DTWSequenceAligner,
    reference_notes: list[NoteEvent],
    reference_chords,
    practice_notes: list[NoteEvent],
    practice_chords,
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], float]]:
    match = glocal_align(
        [chord.pitches for chord in reference_chords],
        [chord.pitches for chord in practice_chords],
        distance_fn=chord_distance,
        gap_open=aligner.gap_open,
        gap_extend=aligner.gap_extend,
        match_bonus=aligner.match_bonus,
        mismatch_penalty=aligner.mismatch_penalty,
    )
    if match is None or not match.pairs:
        return [], {}

    time_map = interpolate_time_map(
        match.pairs,
        [chord.onset for chord in reference_chords],
        [chord.onset for chord in practice_chords],
    )
    pairs: list[tuple[int, int]] = []
    mapped_time_by_pair: dict[tuple[int, int], float] = {}
    for ref_chord_index, mapped_time in time_map.items():
        local = assign_notes_for_chord_pair(
            reference_chords[ref_chord_index],
            reference_notes,
            practice_notes,
            mapped_time=mapped_time,
            window_ms=aligner.note_window_ms,
            max_pitch_distance=aligner.max_pitch_distance,
        )
        pairs.extend(local)
        for pair in local:
            mapped_time_by_pair.setdefault(pair, mapped_time)
    deduped = aligner._dedupe_pairs(pairs)  # noqa: SLF001
    return deduped, mapped_time_by_pair


def analyze(con: sqlite3.Connection, reference_dir: Path, reference_title: str) -> None:
    row = con.execute(
        "select id, filename from reference_pieces where title = ?", (reference_title,)
    ).fetchone()
    if row is None:
        raise SystemExit(f"reference {reference_title!r} not found")
    reference_id, reference_filename = row

    reference_notes = MidiProcessor(str(reference_dir / reference_filename)).extract_notes()
    reference_chords = group_reference_chords(reference_notes)
    candidates = find_adjacency_candidates(reference_notes)
    second_indices = {c.second_index for c in candidates}
    aligner = DTWSequenceAligner()

    segments = con.execute(
        """select s.id, p.audio_url, s.start_time, s.end_time, p.filename
           from segments s join practice_sessions p on p.id = s.practice_id
           where s.reference_id = ? order by p.filename, s.start_time""",
        (reference_id,),
    ).fetchall()

    print()
    print("=" * 80)
    print(f"3. PERFORMANCES AS ARBITER ({reference_title}, {len(segments)} segments)")
    print("=" * 80)
    print(f"{len(candidates)} adjacency candidates in this reference "
          f"({100.0 * len(candidates) / len(reference_notes):.1f}% of {len(reference_notes)} notes)")

    tracked = second_indices | {c.first_index for c in candidates}
    attacks: dict[int, int] = defaultdict(int)
    for segment_id, _, _, _, _ in segments:
        for (ref_index,) in con.execute(
            """select mapped_ref_note_index from performance_notes
               where segment_id = ? and mapped_ref_note_index is not null""",
            (segment_id,),
        ):
            if ref_index in tracked:
                attacks[ref_index] += 1

    # An absolute "matched in zero takes" rule under-detects: a phantom still
    # picks up the occasional spurious pair from a neighbouring same-pitch
    # note. The sharp test is the *ratio* against the first event of the same
    # adjacency, which every take does attack -- a tie artifact is attacked far
    # less often than the note it is tied from.
    suspects: list[tuple[Candidate, int, int, float]] = []
    for candidate in candidates:
        first_attacks = attacks[candidate.first_index]
        second_attacks = attacks[candidate.second_index]
        ratio = (second_attacks / first_attacks) if first_attacks else 0.0
        suspects.append((candidate, first_attacks, second_attacks, ratio))

    flagged = [entry for entry in suspects if entry[1] >= 3 and entry[3] <= 0.3]
    print(f"\nattack ratio = takes attacking the 2nd event / takes attacking the 1st:")
    print(f"   ratio <= 0.30 (and 1st seen 3+ times) : {len(flagged):>4}"
          f"   <- suspected tie artifact")
    print(f"   ratio >  0.30                          : {len(suspects) - len(flagged):>4}"
          f"   <- genuinely re-articulated")
    if flagged:
        print(f"\n{'pitch':>6} {'ref onset':>11} {'ref#1st':>8} {'ref#2nd':>8} "
              f"{'1st seen':>9} {'2nd seen':>9} {'ratio':>6}")
        for candidate, first_attacks, second_attacks, ratio in sorted(flagged, key=lambda e: e[3]):
            print(f"{note_name(candidate.pitch):>6} {candidate.onset:>11.1f} "
                  f"{candidate.first_index:>8} {candidate.second_index:>8} "
                  f"{first_attacks:>9} {second_attacks:>9} {ratio:>6.2f}")

    attacks_by_second_index = {c.second_index: attacks[c.second_index] for c in candidates}
    phantom_indices = {entry[0].second_index for entry in flagged}

    print()
    print("=" * 80)
    print("4. IS THE -4% CONCENTRATED IN AMBIGUOUS PITCH INSTANCES?")
    print("=" * 80)
    print("A pair is 'instance-ambiguous' when another reference note of the same")
    print("pitch lies within +-300ms: exactly where a loose time map can pair the")
    print("wrong instance and still score a correct-pitch match.\n")

    ambiguous_ref = set()
    for index, note in enumerate(reference_notes):
        for other in range(max(0, index - 12), min(len(reference_notes), index + 13)):
            if other == index:
                continue
            if reference_notes[other].pitch == note.pitch and abs(reference_notes[other].onset - note.onset) <= 300.0:
                ambiguous_ref.add(index)
                break

    header = (f"{'take':<24} {'strategy':<10} {'correct':>8} {'clean':>7} {'ambig':>7} "
              f"{'phantom':>8} {'refCov':>7} {'monoViol':>9}")
    print(header)
    print("-" * len(header))

    totals: dict[str, dict[str, float]] = {
        name: defaultdict(float) for name in ("baseline", "refcond")
    }

    for segment_id, midi_path, start_ms, end_ms, filename in segments:
        practice_notes = [
            note for note in MidiProcessor(midi_path).extract_notes()
            if start_ms <= note.onset <= end_ms
        ]
        if not practice_notes:
            continue

        baseline_chords = group_performance_chords(
            practice_notes,
            max_adjacent_gap_ms=aligner.performance_chord_adjacent_gap_ms,
            max_span_ms=aligner.performance_chord_span_ms,
        )
        baseline_pairs, _ = _pairs_for_grouping(
            aligner, reference_notes, reference_chords, practice_notes, baseline_chords
        )
        if not baseline_pairs:
            continue

        baseline_match = glocal_align(
            [c.pitches for c in reference_chords],
            [c.pitches for c in baseline_chords],
            distance_fn=chord_distance,
            gap_open=aligner.gap_open,
            gap_extend=aligner.gap_extend,
            match_bonus=aligner.match_bonus,
            mismatch_penalty=aligner.mismatch_penalty,
        )
        baseline_time_map = interpolate_time_map(
            baseline_match.pairs,
            [c.onset for c in reference_chords],
            [c.onset for c in baseline_chords],
        )

        import bisect

        mapped = sorted(
            (time, len(reference_chords[i].note_indices)) for i, time in baseline_time_map.items()
        )
        times = [entry[0] for entry in mapped]
        sizes = [entry[1] for entry in mapped]
        cardinality = []
        for note in practice_notes:
            position = bisect.bisect_left(times, note.onset)
            options = []
            if position < len(times):
                options.append((abs(times[position] - note.onset), sizes[position]))
            if position > 0:
                options.append((abs(times[position - 1] - note.onset), sizes[position - 1]))
            cardinality.append(min(options)[1] if options else 1)

        refcond_chords = group_performance_chords_ref_conditioned(
            practice_notes,
            cardinality,
            max_adjacent_gap_ms=aligner.performance_chord_adjacent_gap_ms,
            max_span_ms=aligner.performance_chord_span_ms,
        )
        refcond_pairs, _ = _pairs_for_grouping(
            aligner, reference_notes, reference_chords, practice_notes, refcond_chords
        )

        label = f"{filename[:20]}@{start_ms / 1000:.0f}"
        for name, pairs in (("baseline", baseline_pairs), ("refcond", refcond_pairs)):
            correct = [
                (practice_index, ref_index) for practice_index, ref_index in pairs
                if practice_notes[practice_index].pitch == reference_notes[ref_index].pitch
            ]
            ambiguous = sum(1 for _, ref_index in correct if ref_index in ambiguous_ref)
            phantom = sum(1 for _, ref_index in correct if ref_index in phantom_indices)
            clean = len(correct) - ambiguous
            coverage = reference_coverage(pairs, len(reference_notes))
            mono = monotonicity(pairs, practice_notes, reference_notes)

            totals[name]["correct"] += len(correct)
            totals[name]["clean"] += clean
            totals[name]["ambiguous"] += ambiguous
            totals[name]["phantom"] += phantom
            totals[name]["coverage"] += coverage
            totals[name]["mono"] += mono["violations"]

            shown_label = label if name == "baseline" else ""
            print(f"{shown_label:<24} {name:<10} {len(correct):>8} {clean:>7} {ambiguous:>7} "
                  f"{phantom:>8} {coverage:>7.3f} {mono['violations']:>9.0f}")
        print()

    print("=" * len(header))
    base = totals["baseline"]
    treat = totals["refcond"]
    count = max(1, len(segments))
    for key, label in (
        ("correct", "correct-pitch pairs"),
        ("clean", "  of which instance-unambiguous"),
        ("ambiguous", "  of which instance-ambiguous"),
        ("phantom", "  of which phantom (0-take) refs"),
    ):
        delta = treat[key] - base[key]
        pct = (100.0 * delta / base[key]) if base[key] else 0.0
        print(f"{label:<34} baseline {base[key]:>8.0f}   refcond {treat[key]:>8.0f}   "
              f"{delta:>+7.0f} ({pct:+.1f}%)")
    print(f"{'mean reference coverage':<34} baseline {base['coverage'] / count:>8.3f}   "
          f"refcond {treat['coverage'] / count:>8.3f}")
    print(f"{'monotonicity violations':<34} baseline {base['mono']:>8.0f}   "
          f"refcond {treat['mono']:>8.0f}")
    print()
    print("Read it this way: if the loss is concentrated in the 'instance-ambiguous'")
    print("row while the 'instance-unambiguous' row is flat or positive, the -4% is")
    print("mostly baseline collecting credit for pairing the wrong instance of a")
    print("repeated pitch, not refcond losing real notes.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument("--reference-title", default="bach_wtc1_Prelude10")
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    scan_library(con, args.reference_dir)
    show_prelude7_example(args.reference_dir)
    analyze(con, args.reference_dir, args.reference_title)


if __name__ == "__main__":
    main()

"""Probe: which signals actually separate a real chord from sequential notes?

Measures three candidate discriminators for ``chord_grouping``:

1. **Reference-side duration overlap** -- do any reference chord groups look
   sequential (a notated trill/ornament misgrouped as a chord)? Scans the
   whole reference library; needs no performance data or alignment.
2. **Performance-side duration overlap** -- does "the anchor note is still
   held when the next note starts" separate genuine chords from sequential
   material? Ground truth: if two notes in one group map (via the persisted
   alignment's ``mapped_ref_note_index``) to reference notes more than
   ``REF_SEQUENTIAL_MS`` apart, the reference says that material is sequential.
3. **Adjacent-onset-gap threshold sweep** -- does any value of
   ``max_adjacent_gap_ms`` give acceptable grouping precision?

Also reports the one statistic here that has no dependency on the alignment
at all: the share of chord-events that are multi-note, reference vs
performance. Both sides describe the same music, so a large gap is direct
evidence of over-grouping.

Caveat on ground truth for (2) and (3): ``mapped_ref_note_index`` comes from an
alignment that itself used today's grouping, so the labels are biased *toward*
agreeing with the current grouping -- measured precision is an upper bound.
``alignment_eval/perturbations.py`` (``roll_chords``, ``compress_time_range``)
can supply non-circular synthetic ground truth for a stricter rerun.

Run: uv run --extra dev python alignment_eval/probes/chord_grouping_signals_probe.py
"""

from __future__ import annotations

import argparse
import bisect  # noqa: F401 -- kept for parity with sibling probe's helpers
import sqlite3
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.alignment.chord_grouping import (  # noqa: E402
    group_performance_chords,
    group_reference_chords,
)
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.metrics import build_reference_clusters  # noqa: E402
from app.services.midi_processor import MidiProcessor  # noqa: E402

DEFAULT_DB = BACKEND_ROOT / "backend.db"
DEFAULT_REFERENCE_DIR = BACKEND_ROOT.parent / "data" / "reference"

# Reference onsets further apart than this mean the reference considers the
# material sequential, not a chord.
REF_SEQUENTIAL_MS = 30.0
# gap_ratio above this would mark a group "sequential-looking" under the
# duration-overlap hypothesis.
SEQUENTIAL_GAP_RATIO = 0.5
GAP_SWEEP_MS = (15, 20, 25, 30, 35, 40, 50, 60, 70)


def gap_ratio(anchor: NoteEvent, last: NoteEvent) -> float:
    """Onset gap from the group's anchor, normalized by the anchor's duration.

    Scale-free version of "does the anchor still sound when the last note
    starts": ~0 for a chord (held far longer than the group's span), ~1 for
    sequential notes (each releases about when the next arrives).
    """
    if anchor.duration <= 0:
        return float("inf")
    return (last.onset - anchor.onset) / anchor.duration


def anchor_overlap_ms(anchor: NoteEvent, last: NoteEvent) -> float:
    """How long the anchor is still held when the group's last note starts."""
    return (anchor.onset + anchor.duration) - last.onset


@dataclass
class GroupRecord:
    ratio: float
    overlap_ms: float
    size: int


def _ordered_members(notes: list[NoteEvent], indices: tuple[int, ...]) -> list[NoteEvent]:
    return sorted((notes[i] for i in indices), key=lambda note: note.onset)


# --------------------------------------------------------------------------
# 1. reference side
# --------------------------------------------------------------------------


def scan_reference_library(con: sqlite3.Connection, reference_dir: Path) -> None:
    rows = con.execute("select title, filename from reference_pieces order by title").fetchall()
    total_multi = total_bad = total_clusters = total_cluster_bad = 0
    offenders: list[tuple[str, int, int, int, int]] = []
    scanned = 0

    for title, filename in rows:
        if not filename:
            continue
        try:
            events = MidiProcessor(str(reference_dir / filename)).extract_notes()
        except Exception:  # noqa: BLE001 -- a missing/corrupt reference just skips
            continue
        scanned += 1

        multi = bad = 0
        for chord in group_reference_chords(events):
            if len(chord.note_indices) < 2:
                continue
            multi += 1
            members = _ordered_members(events, chord.note_indices)
            if gap_ratio(members[0], members[-1]) > SEQUENTIAL_GAP_RATIO:
                bad += 1

        clusters: dict[int, list[int]] = defaultdict(list)
        for note_index, cluster_id in build_reference_clusters(events).items():
            if cluster_id is not None:
                clusters[cluster_id].append(note_index)
        cluster_bad = 0
        for indices in clusters.values():
            members = _ordered_members(events, tuple(indices))
            if gap_ratio(members[0], members[-1]) > SEQUENTIAL_GAP_RATIO:
                cluster_bad += 1

        total_multi += multi
        total_bad += bad
        total_clusters += len(clusters)
        total_cluster_bad += cluster_bad
        if bad or cluster_bad:
            offenders.append((title, multi, bad, len(clusters), cluster_bad))

    print("=" * 78)
    print("1. REFERENCE-SIDE DURATION OVERLAP (no alignment involved)")
    print("=" * 78)
    print(f"references scanned: {scanned}")
    print(f"group_reference_chords   : {total_multi} multi-note chords, "
          f"{total_bad} sequential-looking (gap_ratio > {SEQUENTIAL_GAP_RATIO})")
    print(f"build_reference_clusters : {total_clusters} clusters, "
          f"{total_cluster_bad} sequential-looking")
    if offenders:
        print("\npieces with any:")
        for entry in offenders[:20]:
            print(f"   {entry}")
    else:
        print("\nno reference piece has a single sequential-looking group -- the tight")
        print("15ms/30ms onset windows already suppress this case entirely.")


# --------------------------------------------------------------------------
# 2 + 3. performance side
# --------------------------------------------------------------------------


def _load_segments(con: sqlite3.Connection, reference_id: str):
    segments = con.execute(
        """select s.id, p.audio_url, s.start_time, s.end_time, p.filename
           from segments s join practice_sessions p on p.id = s.practice_id
           where s.reference_id = ? order by p.filename, s.start_time""",
        (reference_id,),
    ).fetchall()

    loaded = []
    for segment_id, midi_path, start_ms, end_ms, filename in segments:
        try:
            notes = MidiProcessor(midi_path).extract_notes()
        except Exception as exc:  # noqa: BLE001
            print(f"skip {midi_path}: {exc}")
            continue
        window = [note for note in notes if start_ms <= note.onset <= end_ms]
        if not window:
            continue
        mapping = {
            (round(onset, 3), pitch): ref_index
            for onset, pitch, ref_index in con.execute(
                "select onset, pitch, mapped_ref_note_index from performance_notes where segment_id = ?",
                (segment_id,),
            )
        }
        loaded.append((filename, window, mapping))
    return loaded


def _classify(window, mapping, ref_onset, chord) -> str:
    """'genuine' | 'false' | 'unknown' for one grouped chord."""
    members = _ordered_members(window, chord.note_indices)
    refs = [mapping.get((round(note.onset, 3), note.pitch)) for note in members]
    known = [r for r in refs if r is not None and r in ref_onset]
    if len(known) < 2:
        return "unknown"
    spread = max(ref_onset[r] for r in known) - min(ref_onset[r] for r in known)
    return "false" if spread > REF_SEQUENTIAL_MS else "genuine"


def _describe(label: str, records: list[GroupRecord]) -> None:
    if not records:
        print(f"\n{label}: none")
        return
    ratios = sorted(r.ratio for r in records if r.ratio != float("inf"))
    overlaps = sorted(r.overlap_ms for r in records)
    print(f"\n{label}  (n={len(records)})")
    print(f"  gap_ratio: median {statistics.median(ratios):.3f}  mean {statistics.fmean(ratios):.3f}", end="")
    if len(ratios) > 20:
        q = statistics.quantiles(ratios, n=20)
        print(f"  p25 {q[4]:.3f}  p75 {q[14]:.3f}  p95 {q[18]:.3f}")
    else:
        print()
    print(f"  anchor overlap at last onset (ms): median {statistics.median(overlaps):+.1f}  "
          f"min {min(overlaps):+.1f}  max {max(overlaps):+.1f}")
    for threshold in (0.3, 0.4, 0.5, 0.6, 0.8, 1.0):
        count = sum(1 for r in ratios if r > threshold)
        print(f"    split at gap_ratio > {threshold}: {count}/{len(ratios)} "
              f"({100.0 * count / len(ratios):.1f}%)")


def analyze_performance_side(con: sqlite3.Connection, reference_dir: Path, reference_title: str) -> None:
    row = con.execute(
        "select id, filename from reference_pieces where title = ?", (reference_title,)
    ).fetchone()
    if row is None:
        raise SystemExit(f"reference {reference_title!r} not found")
    reference_id, reference_filename = row

    ref_events = MidiProcessor(str(reference_dir / reference_filename)).extract_notes()
    ref_chords = group_reference_chords(ref_events)
    ref_multi = sum(1 for c in ref_chords if len(c.note_indices) > 1)
    ref_onset = {
        note_index: onset
        for note_index, onset in con.execute(
            "select note_index, onset from reference_notes where reference_id = ?", (reference_id,)
        )
    }

    loaded = _load_segments(con, reference_id)
    if not loaded:
        print(f"\nno segments found for {reference_title}")
        return

    print()
    print("=" * 78)
    print(f"2. PERFORMANCE-SIDE DURATION OVERLAP ({reference_title}, {len(loaded)} segments)")
    print("=" * 78)

    genuine: list[GroupRecord] = []
    false_chord: list[GroupRecord] = []
    unknown: list[GroupRecord] = []
    per_segment = []

    for filename, window, mapping in loaded:
        chords = group_performance_chords(window)
        multi = [c for c in chords if len(c.note_indices) > 1]
        seg_false = 0
        for chord in multi:
            members = _ordered_members(window, chord.note_indices)
            record = GroupRecord(
                ratio=gap_ratio(members[0], members[-1]),
                overlap_ms=anchor_overlap_ms(members[0], members[-1]),
                size=len(members),
            )
            verdict = _classify(window, mapping, ref_onset, chord)
            if verdict == "genuine":
                genuine.append(record)
            elif verdict == "false":
                false_chord.append(record)
                seg_false += 1
            else:
                unknown.append(record)
        per_segment.append((filename, len(chords), len(multi), seg_false))

    print(f"{'take':<28} {'events':>7} {'multi':>7} {'false':>7} {'false% of multi':>16}")
    for filename, total, multi_n, false_n in per_segment:
        pct = (100.0 * false_n / multi_n) if multi_n else 0.0
        print(f"{filename:<28} {total:>7} {multi_n:>7} {false_n:>7} {pct:>15.1f}%")

    print(f"\ngenuine (reference agrees, onsets within {REF_SEQUENTIAL_MS:.0f}ms): {len(genuine)}")
    print(f"false   (reference says sequential):                {len(false_chord)}")
    print(f"unknown (fewer than 2 aligned members):            {len(unknown)}")
    _describe("GENUINE chords", genuine)
    _describe("FALSE chords", false_chord)
    print("\nIf these two distributions coincide, duration overlap cannot be used to")
    print("split chords from runs: it tracks polyphony (a held voice under a moving")
    print("one) rather than simultaneity.")

    # ---- 3. gap sweep ----
    print()
    print("=" * 78)
    print("3. ADJACENT-GAP THRESHOLD SWEEP")
    print("=" * 78)
    iois = []
    for _, window, _ in loaded:
        iois += [b.onset - a.onset for a, b in zip(window, window[1:]) if b.onset > a.onset]
    print(f"reference multi-note share: {100.0 * ref_multi / len(ref_chords):.1f}% "
          f"({ref_multi}/{len(ref_chords)})  <-- performance should roughly match this")
    print(f"performance successive-onset IOI: median {statistics.median(iois):.1f}ms")
    print()
    print(f"{'gap_ms':>7} {'multi groups':>13} {'genuine':>9} {'false':>7} "
          f"{'precision':>10} {'multi% of events':>17}")
    for gap in GAP_SWEEP_MS:
        genuine_n = false_n = multi_n = events = 0
        for _, window, mapping in loaded:
            chords = group_performance_chords(window, max_adjacent_gap_ms=float(gap))
            events += len(chords)
            for chord in chords:
                if len(chord.note_indices) < 2:
                    continue
                multi_n += 1
                verdict = _classify(window, mapping, ref_onset, chord)
                if verdict == "genuine":
                    genuine_n += 1
                elif verdict == "false":
                    false_n += 1
        judged = genuine_n + false_n
        precision = (100.0 * genuine_n / judged) if judged else 0.0
        print(f"{gap:>7} {multi_n:>13} {genuine_n:>9} {false_n:>7} "
              f"{precision:>9.1f}% {100.0 * multi_n / events:>16.1f}%")
    print("\nA precision curve that stays flat across this whole range means the")
    print("adjacent-gap threshold is not mistuned -- the signal does not separate")
    print("the classes at any value.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument("--reference-title", default="bach_wtc1_Prelude10")
    parser.add_argument("--reference-scan-only", action="store_true")
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    scan_reference_library(con, args.reference_dir)
    if not args.reference_scan_only:
        analyze_performance_side(con, args.reference_dir, args.reference_title)


if __name__ == "__main__":
    main()

"""Generate a standalone HTML view comparing chord-grouping strategies.

Renders, on one shared pitch grid: reference notes as hollow outlines (placed at
their mapped performance time), performance notes as solid bars, and two ribbon
lanes underneath showing how ``group_performance_chords`` (baseline) and the
reference-conditioned variant each carve those notes into chord-events.

Windows are auto-selected as the regions where the two strategies disagree
most, which is where there is anything to look at. Reference notes flagged as
suspected tie artifacts (see ``reference_midi_artifacts_probe``) are marked.

Run:
  uv run --extra dev python alignment_eval/probes/export_grouping_view.py \
      --out /tmp/grouping_view.html
"""

from __future__ import annotations

import argparse
import bisect
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from alignment_eval.probes.ref_conditioned_grouping_probe import (  # noqa: E402
    group_performance_chords_ref_conditioned,
)
from alignment_eval.probes.reference_midi_artifacts_probe import (  # noqa: E402
    find_adjacency_candidates,
)
from app.alignment.chord_alignment import (  # noqa: E402
    chord_distance,
    glocal_align,
    interpolate_time_map,
)
from app.alignment.chord_grouping import group_performance_chords, group_reference_chords  # noqa: E402
from app.alignment.dtw_aligner import DTWSequenceAligner  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.midi_processor import MidiProcessor  # noqa: E402

DEFAULT_DB = BACKEND_ROOT / "backend.db"
DEFAULT_REFERENCE_DIR = BACKEND_ROOT.parent / "data" / "reference"
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
WINDOW_MS = 4500.0


def note_name(pitch: int) -> str:
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}"


def _cardinality_from_time_map(practice_notes, reference_chords, time_map) -> list[int]:
    if not time_map:
        return [1] * len(practice_notes)
    mapped = sorted((t, len(reference_chords[i].note_indices)) for i, t in time_map.items())
    times = [entry[0] for entry in mapped]
    sizes = [entry[1] for entry in mapped]
    out = []
    for note in practice_notes:
        position = bisect.bisect_left(times, note.onset)
        options = []
        if position < len(times):
            options.append((abs(times[position] - note.onset), sizes[position]))
        if position > 0:
            options.append((abs(times[position - 1] - note.onset), sizes[position - 1]))
        out.append(min(options)[1] if options else 1)
    return out


def _group_id_per_note(groups, note_count: int) -> list[int]:
    owner = [-1] * note_count
    for group_index, chord in enumerate(groups):
        for note_index in chord.note_indices:
            owner[note_index] = group_index
    return owner


def build_reference_view(
    con: sqlite3.Connection,
    reference_dir: Path,
    reference_title: str,
    max_windows: int,
    focus_ref_onset: float | None,
) -> dict | None:
    row = con.execute(
        "select id, filename from reference_pieces where title = ?", (reference_title,)
    ).fetchone()
    if row is None:
        return None
    reference_id, reference_filename = row

    reference_notes = MidiProcessor(str(reference_dir / reference_filename)).extract_notes()
    reference_chords = group_reference_chords(reference_notes)
    aligner = DTWSequenceAligner()

    chord_of_ref_note: dict[int, int] = {}
    for chord_index, chord in enumerate(reference_chords):
        for ref_index in chord.note_indices:
            chord_of_ref_note[ref_index] = chord_index

    segments = con.execute(
        """select s.id, p.audio_url, s.start_time, s.end_time, p.filename
           from segments s join practice_sessions p on p.id = s.practice_id
           where s.reference_id = ? order by p.filename, s.start_time""",
        (reference_id,),
    ).fetchall()
    if not segments:
        return None

    # suspected tie artifacts: zero-gap same-pitch adjacency whose second event
    # the performances rarely attack (see reference_midi_artifacts_probe)
    candidates = find_adjacency_candidates(reference_notes)
    tracked = {c.first_index for c in candidates} | {c.second_index for c in candidates}
    attacks: dict[int, int] = defaultdict(int)
    for segment_id, *_ in segments:
        for (ref_index,) in con.execute(
            """select mapped_ref_note_index from performance_notes
               where segment_id = ? and mapped_ref_note_index is not null""",
            (segment_id,),
        ):
            if ref_index in tracked:
                attacks[ref_index] += 1
    flagged_refs = {
        c.second_index: (attacks[c.first_index], attacks[c.second_index])
        for c in candidates
        if attacks[c.first_index] >= 3
        and (attacks[c.second_index] / attacks[c.first_index]) <= 0.3
    }

    # pick the take with the most baseline over-grouping -- the most to look at
    best = None
    for segment_id, midi_path, start_ms, end_ms, filename in segments:
        practice_notes = [
            note for note in MidiProcessor(midi_path).extract_notes()
            if start_ms <= note.onset <= end_ms
        ]
        if len(practice_notes) < 50:
            continue
        baseline_chords = group_performance_chords(
            practice_notes,
            max_adjacent_gap_ms=aligner.performance_chord_adjacent_gap_ms,
            max_span_ms=aligner.performance_chord_span_ms,
        )
        multi = sum(1 for c in baseline_chords if len(c.note_indices) > 1)
        share = multi / len(baseline_chords) if baseline_chords else 0.0
        if best is None or share > best[0]:
            best = (share, segment_id, midi_path, start_ms, end_ms, filename, practice_notes,
                    baseline_chords)
    if best is None:
        return None
    _, segment_id, midi_path, start_ms, end_ms, filename, practice_notes, baseline_chords = best

    match = glocal_align(
        [chord.pitches for chord in reference_chords],
        [chord.pitches for chord in baseline_chords],
        distance_fn=chord_distance,
        gap_open=aligner.gap_open,
        gap_extend=aligner.gap_extend,
        match_bonus=aligner.match_bonus,
        mismatch_penalty=aligner.mismatch_penalty,
    )
    if match is None or not match.pairs:
        return None
    time_map = interpolate_time_map(
        match.pairs,
        [chord.onset for chord in reference_chords],
        [chord.onset for chord in baseline_chords],
    )

    cardinality = _cardinality_from_time_map(practice_notes, reference_chords, time_map)
    refcond_chords = group_performance_chords_ref_conditioned(
        practice_notes,
        cardinality,
        max_adjacent_gap_ms=aligner.performance_chord_adjacent_gap_ms,
        max_span_ms=aligner.performance_chord_span_ms,
    )

    baseline_owner = _group_id_per_note(baseline_chords, len(practice_notes))
    refcond_owner = _group_id_per_note(refcond_chords, len(practice_notes))

    # a note "changed" when its baseline groupmates differ from its refcond ones
    baseline_members = [set(c.note_indices) for c in baseline_chords]
    refcond_members = [set(c.note_indices) for c in refcond_chords]
    changed = [
        baseline_members[baseline_owner[i]] != refcond_members[refcond_owner[i]]
        if baseline_owner[i] >= 0 and refcond_owner[i] >= 0 else False
        for i in range(len(practice_notes))
    ]

    # local tempo ratio, to draw reference durations on the performance timeline
    mapped_pairs = sorted(
        (reference_chords[r].onset, time_map[r]) for r in time_map
    )
    ref_axis = [entry[0] for entry in mapped_pairs]
    perf_axis = [entry[1] for entry in mapped_pairs]
    if len(ref_axis) >= 2 and (ref_axis[-1] - ref_axis[0]) > 0:
        tempo_ratio = (perf_axis[-1] - perf_axis[0]) / (ref_axis[-1] - ref_axis[0])
    else:
        tempo_ratio = 1.0

    def mapped_time_for_ref_note(ref_index: int) -> float | None:
        chord_index = chord_of_ref_note.get(ref_index)
        if chord_index is None:
            return None
        return time_map.get(chord_index)

    # window selection: most changed notes, non-overlapping
    windows = []
    if focus_ref_onset is not None:
        nearest = min(
            range(len(reference_notes)),
            key=lambda i: abs(reference_notes[i].onset - focus_ref_onset),
        )
        anchor = mapped_time_for_ref_note(nearest)
        if anchor is not None:
            windows.append((anchor - WINDOW_MS / 2, "reported tie artifact"))

    if len(windows) < max_windows:
        scores = []
        step = WINDOW_MS / 2
        cursor = practice_notes[0].onset
        while cursor < practice_notes[-1].onset:
            count = sum(
                1 for i, note in enumerate(practice_notes)
                if cursor <= note.onset < cursor + WINDOW_MS and changed[i]
            )
            scores.append((count, cursor))
            cursor += step
        scores.sort(reverse=True)
        chosen: list[float] = []
        for count, start in scores:
            if count == 0:
                break
            if all(abs(start - other) >= WINDOW_MS for other in chosen):
                chosen.append(start)
                windows.append((start, f"{count} notes regrouped"))
            if len(windows) >= max_windows:
                break

    views = []
    for window_start, caption in windows:
        window_end = window_start + WINDOW_MS
        note_indices = [
            i for i, note in enumerate(practice_notes)
            if window_start <= note.onset <= window_end
        ]
        if not note_indices:
            continue

        ref_items = []
        for ref_index, ref_note in enumerate(reference_notes):
            mapped = mapped_time_for_ref_note(ref_index)
            if mapped is None or not (window_start <= mapped <= window_end):
                continue
            chord_index = chord_of_ref_note[ref_index]
            ref_items.append({
                "pitch": ref_note.pitch,
                "onset": round(mapped, 1),
                "dur": round(max(30.0, ref_note.duration * tempo_ratio), 1),
                "card": len(reference_chords[chord_index].note_indices),
                "flag": ref_index in flagged_refs,
                "idx": ref_index,
            })

        def groups_in_window(chords, owner):
            seen = {owner[i] for i in note_indices if owner[i] >= 0}
            out = []
            for group_index in sorted(seen):
                members = sorted(
                    chords[group_index].note_indices,
                    key=lambda i: practice_notes[i].onset,
                )
                out.append({
                    "start": round(practice_notes[members[0]].onset, 1),
                    "end": round(practice_notes[members[-1]].onset, 1),
                    "size": len(members),
                    "pitches": [practice_notes[i].pitch for i in members],
                })
            return out

        views.append({
            "caption": caption,
            "start": round(window_start, 1),
            "end": round(window_end, 1),
            "notes": [
                {
                    "pitch": practice_notes[i].pitch,
                    "onset": round(practice_notes[i].onset, 1),
                    "dur": round(practice_notes[i].duration, 1),
                    "changed": changed[i],
                }
                for i in note_indices
            ],
            "refNotes": ref_items,
            "baseline": groups_in_window(baseline_chords, baseline_owner),
            "refcond": groups_in_window(refcond_chords, refcond_owner),
        })

    baseline_multi = sum(1 for c in baseline_chords if len(c.note_indices) > 1)
    refcond_multi = sum(1 for c in refcond_chords if len(c.note_indices) > 1)
    reference_multi = sum(1 for c in reference_chords if len(c.note_indices) > 1)

    return {
        "title": reference_title,
        "take": Path(filename).name,
        "segmentStart": round(start_ms, 1),
        "stats": {
            "referenceEvents": len(reference_chords),
            "referenceMultiPct": round(100.0 * reference_multi / len(reference_chords), 1),
            "baselineEvents": len(baseline_chords),
            "baselineMultiPct": round(100.0 * baseline_multi / len(baseline_chords), 1),
            "refcondEvents": len(refcond_chords),
            "refcondMultiPct": round(100.0 * refcond_multi / len(refcond_chords), 1),
            "changedNotes": sum(1 for flag in changed if flag),
            "totalNotes": len(practice_notes),
            "adjacencyCandidates": len(candidates),
            "flaggedArtifacts": len(flagged_refs),
        },
        "flagged": [
            {
                "idx": ref_index,
                "pitch": note_name(reference_notes[ref_index].pitch),
                "onset": round(reference_notes[ref_index].onset, 1),
                "firstSeen": counts[0],
                "secondSeen": counts[1],
            }
            for ref_index, counts in sorted(flagged_refs.items())
        ],
        "views": views,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--template", type=Path, default=Path(__file__).with_name("grouping_view_template.html"))
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    payload = []
    for title, focus in (("bach_wtc1_Prelude10", None), ("bach_wtc2_Prelude7", 17234.0)):
        view = build_reference_view(con, args.reference_dir, title, max_windows=3, focus_ref_onset=focus)
        if view is not None:
            payload.append(view)
            print(f"{title}: {len(view['views'])} windows, "
                  f"{view['stats']['changedNotes']}/{view['stats']['totalNotes']} notes regrouped, "
                  f"{view['stats']['flaggedArtifacts']} flagged artifacts")

    template = args.template.read_text()
    args.out.write_text(template.replace("__DATA__", json.dumps(payload)))
    print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()

"""Interval-pattern detection and synthesis for scale/arpeggio drills.

Two directions over the same catalog (``app.alignment.pattern_catalog``):

- ``synthesize_pattern_notes`` turns pattern parameters into a concrete note
  list, so a recognized drill can be materialized as an ordinary reference
  without a MIDI file existing for it.
- ``detect_patterns`` goes the other way: it finds occurrences of a catalog
  pattern in a note sequence by matching *relative* interval runs, so key,
  start-octave and hand fall out as parameters rather than needing a separate
  reference per combination.

The detector only has to identify a pattern and bound its span. All quality
judgement -- wrong notes, timing, coverage, per-note metrics -- stays in the
unchanged ``fine_align``/``PerformanceAnalyzer`` path that afterwards runs
against the materialized reference.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, replace
from statistics import median

from app.alignment.chord_grouping import group_performance_chords
from app.alignment.pattern_catalog import (
    FAMILIES,
    FAMILIES_BY_NAME,
    NOTE_DURATION_MS,
    VELOCITY,
    PatternFamily,
    PatternMatch,
)
from app.schemas.note import NoteEvent

# A single wrong note breaks the ascending/descending delta chain in exactly
# two places -- the transition into the bad note and the transition out of
# it -- splitting one true run into two fragments separated by that one note.
# Tolerating a gap this size when stitching fragments back together (see
# ``_stitch_runs``) recovers the whole run as one match instead of two
# below-threshold ones; going much larger risks bridging two genuinely
# unrelated scalar fragments that happen to share a tonic by coincidence.
# Mirrors the same "recover from one bad patch, don't paper over everything"
# intent as ``seed_window_stitch_chords`` in ``dtw_aligner.py``, at a scale
# appropriate to single notes rather than whole chord windows.
_STITCH_GAP_NOTES = 2

# A real drill take, unlike a synthesized one, has notes close enough
# together that ``group_performance_chords`` sometimes folds two of them
# into one chord (a fast run rolled slightly, or a slurred transition) --
# and since ``_build_note_streams`` can only keep one pitch per chord per
# stream, the *other* pitch simply never appears in either stream. That
# shows up as one delta covering two real scale/arp steps at once (e.g. a
# dropped E in ...D, [E], F... reads as D->F, the sum of D->E and E->F)
# rather than as a wrong note -- diagnosed against a real practice take
# (``data/performance/20241004_scales.mid``): 5 of its 12 scales went
# undetected, each with the *same* run genuinely present but broken into
# too many too-short pieces for ``_stitch_runs``'s position-gap tolerance to
# ever see, and every one of those breaks was a dropped note reading as
# exactly the two-step combined interval, not an arbitrary wrong pitch (that
# case is already handled by ``_STITCH_GAP_NOTES``). ``_scan_cycle`` tolerates
# this specific shape of break *inside* a single scan instead of ending the
# run there.
#
# Bounded by a per-skip cooldown rather than a flat count or an unbounded
# rate. A flat count sized for the worst real key (E major: 8 folds in ~90
# notes) is then available *anywhere*, all at once -- and a first version of
# this that instead scaled the budget with total notes consumed so far
# (allowing more tolerance the longer a run had already run) let a handful
# of ordinary tonal passages coast across the splice between two completely
# unrelated adjacent takes in the same recording, chaining them into one
# giant, wrong, cross-take "run": once a run is long enough to have earned
# a large budget, that budget is sitting right there to spend all at once on
# a genuinely different passage that starts immediately after it, which is
# exactly the failure a cap must prevent. A cooldown instead requires a
# stretch of ordinary, unassisted matching between tolerated folds, which a
# real chord-grouping fold satisfies easily (folds in the practice data are
# many notes apart even in the worst key) but a dense cluster of unrelated
# transitions at a splice point cannot.
_SKIP_COOLDOWN_NOTES = 6
# Backstop against a pathological, extremely long recording accumulating an
# unbounded number of well-spaced tolerated folds; real takes never come
# close (E major's worst case is 8).
_MAX_SKIPS_PER_SCAN = 12

# ``_stitch_runs`` only bridges a gap between two fragments that are each
# already at least this substantial. A *single* verified delta (matched_count
# 2) is common in any tonal material by pure coincidence -- one incidental
# whole-tone/semitone step matches some phase for some tonic -- and a full
# practice take of 12 back-to-back scales has essentially no "junk"
# separating them for such coincidences to land in. Without this floor,
# ``_STITCH_GAP_NOTES`` chains many two-note coincidences (each individually
# harmless) end to end into one enormous, nonsensical run spanning several
# unrelated scales -- found by tracing exactly this against the same real
# practice take that motivated ``_scan_cycle``: right after that fix,
# several keys' "best" candidate for a tonic turned out to be a ~100+-note
# blob built almost entirely out of two-note fragments. 3 is the smallest
# value that still clears that floor while also bridging a real, messier
# passage in the same file (several performance slips clustered together
# approaching a high apex, each individually only a 3-4 note fragment) --
# lower and the blob comes back; higher and that passage stops recovering.
# Comfortably below ``family.min_run_notes`` (15/7) regardless, since the
# two fragments either side of one genuine wrong note are what this
# principally needs to bridge, and those are ordinarily most of a real take.
_STITCH_MIN_FRAGMENT_NOTES = 3

# How many notes ``_match_from_run`` will trim from a contaminated edge
# before giving up (see its docstring). One is the observed case (a single
# leading note bled in from an adjacent take); a small margin above that
# covers a coincidental contamination at both ends without opening the door
# to trimming away a large fraction of a short, borderline-length run just
# to force it to pass.
_MAX_ANCHOR_TRIM = 3

# Reading a messy edge note by note (see ``_follow_pattern``): how many pattern
# notes may be missing between two played ones, how long a silence (in typical
# note spacings) still belongs to the same run, and what a wrong note costs
# relative to a right one.
_EDGE_LOOKAHEAD = 5
_EDGE_MAX_GAP_STEPS = 6.0
_EDGE_WRONG_NOTE_COST = 0.5
# A silence this long before the first note marks a deliberate start there.
_START_PAUSE_STEPS = 2.5
# When only one half of an up-and-down run verified cleanly, how much of the
# other half must be there for the whole to count as a drill.
_MIN_OTHER_HALF_SHARE = 0.6
# Hands together: the distances looked for (one or two octaves), how close in
# time the partner note must be, and how much of the drill must have one.
_HANDS_APART = (12, 24)
_HANDS_WINDOW_MS = 100.0
_MIN_DOUBLED_SHARE = 0.6
# A finished match with fewer than half its notes in place is a chance
# resemblance inside a piece, not a drill.
_MIN_CONFIDENCE = 0.5


def pattern_pitches(
    family: PatternFamily,
    start_pitch: int,
    octaves: int,
    *,
    repeat_apex: bool | None = None,
    tail_trim: int = 0,
) -> list[int]:
    """Ascend ``octaves`` octaves from ``start_pitch``, then descend back.

    ``repeat_apex`` defaults to the family's own convention (the scale files
    play the top note twice at the turnaround, the arp files do not) and
    ``tail_trim`` drops notes from the end -- both exist so a legacy
    hand-authored reference can be reproduced exactly rather than merely
    closely. The arp files stop one note short of returning to the root, and
    that off-by-one has to survive a round trip or the backfill would silently
    rewrite ~500 segments' worth of reference notes.
    """
    if repeat_apex is None:
        repeat_apex = family.repeat_apex

    pitches = [start_pitch]
    cursor = start_pitch
    steps_per_octave = len(family.ascending_cycle)
    for index in range(octaves * steps_per_octave):
        cursor += family.ascending_cycle[index % steps_per_octave]
        pitches.append(cursor)

    if repeat_apex:
        pitches.append(cursor)
    for index in range(octaves * steps_per_octave):
        cursor += family.descending_cycle[index % steps_per_octave]
        pitches.append(cursor)

    if tail_trim > 0:
        pitches = pitches[:-tail_trim]
    return pitches


def synthesize_pattern_notes(
    family: PatternFamily,
    start_pitch: int,
    octaves: int,
    *,
    repeat_apex: bool | None = None,
    tail_trim: int = 0,
    hold_ms: float | None = None,
) -> list[NoteEvent]:
    """Render pattern parameters onto the drill library's even grid.

    Onsets accumulate from durations rather than being ``index * GRID_MS``,
    because the apex is held longer than one grid step in the scale drills
    (750ms) and the entire descent shifts by that surplus. The final note is
    held for the same length, symmetrically.
    """
    if hold_ms is None:
        hold_ms = family.hold_ms

    pitches = pattern_pitches(
        family,
        start_pitch,
        octaves,
        repeat_apex=repeat_apex,
        tail_trim=tail_trim,
    )
    apex_index = octaves * len(family.ascending_cycle)
    final_index = len(pitches) - 1

    notes: list[NoteEvent] = []
    onset = 0.0
    for index, pitch in enumerate(pitches):
        duration = hold_ms if index in (apex_index, final_index) else NOTE_DURATION_MS
        notes.append(
            NoteEvent(
                note_id=f"ref-{index}",
                pitch=pitch,
                onset=onset,
                duration=duration,
                velocity=VELOCITY,
            )
        )
        onset += duration
    return notes


@dataclass(frozen=True)
class _StreamNote:
    """One note projected onto a monophonic stream for delta matching.

    Carries the note's index in the original list handed to ``detect_patterns``
    so a match can report ``note_indices``/``start_time``/``end_time`` without
    the matching logic below ever touching the original list itself.
    """

    note_index: int
    pitch: int
    onset: float
    duration: float


@dataclass(frozen=True)
class _Run:
    """A verified interval-cycle match, in stream-position coordinates.

    Positions are indices into one ``_StreamNote`` stream, not the original
    note list -- ``_match_from_run`` does that translation once, at the end,
    after stitching has finished moving spans around.
    """

    family: PatternFamily
    tonic_pc: int
    start: int  # inclusive stream position
    end: int  # inclusive stream position
    # Notes actually verified by the delta chain. Excludes any notes bridged
    # by ``_stitch_runs`` between two fragments, so a stitched run's
    # confidence correctly reflects the bridged note(s) as unmatched rather
    # than silently counting them for free.
    matched_count: int
    # How many raw runs ``_stitch_runs`` bridged together to build this one
    # (1 for a fresh raw run, summed across a merge). See
    # ``_resolve_overlaps`` for why this -- not confidence -- is the primary
    # signal for choosing between two overlapping candidates: closely
    # related keys (e.g. Ab/Eb major, sharing 6 of 7 scale degrees) can both
    # explain the same real take reasonably well by *matched_count*, but the
    # correct one is normally one clean scan (fragment_count near 1) while
    # the wrong one has to be patched together out of several short,
    # coincidental pieces (fragment_count in the high single digits) to
    # reach a comparable total.
    fragment_count: int


def detect_patterns(notes: list[NoteEvent]) -> list[PatternMatch]:
    """Find scale/arpeggio drills by matching relative interval runs.

    A drill is defined purely by its cyclic interval sequence (see
    ``pattern_catalog``), so this looks for stretches where consecutive
    pitch deltas repeat a family's ``ascending_cycle``, then apply three
    independent guards before accepting one, all measured against the real
    64-file reference library (37 drills, 27 repertoire pieces) rather than
    picked a priori: a minimum note count (``family.min_run_notes``, a cheap
    early reject), a minimum octave span (``family.min_octaves``), and a hard
    requirement that the run actually turns around -- rises to an apex and
    comes back down, rather than just running in one direction for a while
    (see ``_has_turnaround``). The first guard alone lets 257 false matches
    through on real repertoire (confidence cannot catch these: it is scored
    against the match's own derived extent, so a short passage scores ~1.0
    by construction); all three together leave 2, without missing any of the
    37 genuine drills. Key, octave and hand all fall out of the matched span
    rather than being known in advance -- see ``_match_from_run`` for how
    ``tonic_pc``/``start_pitch``/``octaves`` are recovered from it.

    Runs through each of up to two monophonic streams (see
    ``_build_note_streams``) independently, then resolves any matches that
    end up claiming the same notes (e.g. the same run being found, with a
    momentarily different tonic hypothesis, from more than one starting
    phase, or two related-key misreadings of one real take) by keeping
    whichever is the more solidly-supported candidate -- see
    ``_resolve_overlaps``.
    """
    if not notes:
        return []

    candidates: list[tuple[PatternMatch, int]] = []
    for stream in _build_note_streams(notes):
        for family in FAMILIES:
            for run in _stitch_runs(_raw_runs(stream, family), family):
                match = _match_from_run(stream, run)
                if match is not None:
                    candidates.append((match, run.fragment_count))
                    continue
                match = _match_from_half_run(notes, stream, run)
                if match is not None:
                    # Always yields to a run that verified in both directions.
                    candidates.append((match, run.fragment_count + len(notes)))
    return _join_hands(notes, _settle_edges(notes, _resolve_overlaps(candidates)))


def _pattern_pitches_below(family: PatternFamily, tonic_pc: int, pitch: int, floor: int) -> list[int]:
    """The pattern's pitches from just under ``pitch`` down to ``floor``."""
    degrees = {tonic_pc % 12}
    for step in family.ascending_cycle:
        degrees.add((max(degrees, key=lambda pc: (pc - tonic_pc) % 12) + step) % 12)
    return [p for p in range(pitch - 1, floor - 1, -1) if p % 12 in degrees]


def _follow_pattern(
    notes: list[NoteEvent],
    order: list[int],
    from_onset: float,
    expected: list[int],
    step_ms: float,
) -> list[int]:
    """Walk ``order`` (note indices leading away from a verified run) picking
    out ``expected`` pitches in sequence, past wrong and missing notes.

    Works the same outward in either direction, since a drill descends from
    its verified part towards the root both ways: forwards in time after the
    apex, backwards before it. Keeps the best-scoring prefix, so it stops
    where wrong notes take over.
    """
    hits: list[int] = []
    kept, score, best, position, last_onset = 0, 0.0, 0.0, 0, from_onset
    for index in order:
        note = notes[index]
        if position >= len(expected) or abs(note.onset - last_onset) > _EDGE_MAX_GAP_STEPS * step_ms:
            break
        window = expected[position : position + _EDGE_LOOKAHEAD]
        if note.pitch in window:
            position += window.index(note.pitch) + 1
            hits.append(index)
            last_onset = note.onset
            score += 1.0
            if score > best:
                best, kept = score, len(hits)
        else:
            score -= _EDGE_WRONG_NOTE_COST
    return hits[:kept]


def _typical_step(onsets: list[float]) -> float:
    gaps = [later - earlier for earlier, later in zip(onsets, onsets[1:]) if later > earlier]
    return median(gaps) if gaps else NOTE_DURATION_MS


def _match_from_half_run(notes: list[NoteEvent], stream: list[_StreamNote], run: _Run) -> PatternMatch | None:
    """Recognize a drill of which only the way up, or the way down, is clean.

    A wrong note every few notes breaks one half into fragments too short to
    stitch, leaving an (almost) one-directional run that ``_match_from_run``
    rightly refuses on its own. The other half is then looked for note by note.
    """
    family = run.family
    if run.matched_count < family.min_run_notes:
        return None
    span = stream[run.start : run.end + 1]
    # The clean half runs from the apex outwards, and the apex is the tonic. A
    # note or two of the other half may have verified along with it.
    peak = max(range(len(span)), key=lambda position: span[position].pitch)
    descending = len(span) - peak > peak + 1
    outward = span[peak:] if descending else span[peak::-1]
    for _ in range(_MAX_ANCHOR_TRIM):
        if outward[0].pitch % 12 == run.tonic_pc:
            break
        outward = outward[1:]
    if len(outward) < family.min_run_notes or outward[0].pitch % 12 != run.tonic_pc:
        return None
    apex = outward[0]

    by_time = sorted(range(len(notes)), key=lambda index: notes[index].onset)
    if descending:
        order = [index for index in reversed(by_time) if notes[index].onset < apex.onset]
    else:
        order = [index for index in by_time if notes[index].onset > apex.onset]
    step = _typical_step(sorted(note.onset for note in span))
    expected = _pattern_pitches_below(family, run.tonic_pc, apex.pitch, 0)
    other = _follow_pattern(notes, order, apex.onset, expected, step)
    while other and notes[other[-1]].pitch % 12 != run.tonic_pc:
        other.pop()
    if not other:
        return None
    start_pitch = notes[other[-1]].pitch
    octaves = (apex.pitch - start_pitch) // 12
    half_length = octaves * len(family.ascending_cycle)
    if octaves < family.min_octaves or len(other) < _MIN_OTHER_HALF_SHARE * half_length:
        return None
    verified = [note for note in outward if note.pitch >= start_pitch]
    if len(verified) < _MIN_OTHER_HALF_SHARE * half_length:
        return None

    indices = sorted({*other, *(note.note_index for note in verified)}, key=lambda index: notes[index].onset)
    expected_notes = len(pattern_pitches(family, start_pitch, octaves))
    return PatternMatch(
        family=family.name,
        tonic_pc=run.tonic_pc,
        start_pitch=start_pitch,
        octaves=octaves,
        note_indices=tuple(indices),
        start_time=notes[indices[0]].onset,
        end_time=max(notes[index].onset + notes[index].duration for index in indices),
        confidence=round(min(len(indices) / expected_notes, 1.0), 4),
    )


def _settle_edges(notes: list[NoteEvent], matches: list[PatternMatch]) -> list[PatternMatch]:
    """Give each match its true first and last note.

    Verified runs stop at the last clean interval, so slips near the root cut
    a drill short, and back-to-back drills can share a chord group at the
    join. Missing edge notes are picked up from notes no other match claims,
    and a match never extends into the next one.
    """
    claimed = {index for match in matches for index in match.note_indices}
    by_time = sorted(range(len(notes)), key=lambda index: notes[index].onset)
    settled: list[PatternMatch] = []
    for match in matches:
        family = FAMILIES_BY_NAME[match.family]
        indices = sorted(match.note_indices, key=lambda index: notes[index].onset)
        first, last = notes[indices[0]], notes[indices[-1]]
        step = _typical_step([notes[index].onset for index in indices])

        def below(note: NoteEvent) -> list[int]:
            return _pattern_pitches_below(family, match.tonic_pc, note.pitch, match.start_pitch)

        before = [index for index in reversed(by_time) if notes[index].onset < first.onset and index not in claimed]
        after = [index for index in by_time if notes[index].onset > last.onset and index not in claimed]
        head = _follow_pattern(notes, before, first.onset, below(first), step)
        tail = _follow_pattern(notes, after, last.onset, below(last), step)
        added = len(head) + len(tail)
        indices = [*reversed(head), *indices, *tail]
        claimed.update(indices)

        start_pitch, octaves = match.start_pitch, match.octaves
        opening = notes[indices[0]]
        if opening.pitch > start_pitch and opening.pitch % 12 == match.tonic_pc:
            # Started an octave up and ran past the start on the way down: the
            # drill is the one that was started.
            earlier = [notes[index].onset for index in before if notes[index].onset < opening.onset]
            deliberate = not earlier or opening.onset - earlier[0] >= _START_PAUSE_STEPS * step
            apex = max(notes[index].pitch for index in indices)
            higher_octaves = round((apex - opening.pitch) / 12)
            if deliberate and higher_octaves >= family.min_octaves:
                start_pitch, octaves = opening.pitch, higher_octaves
                while notes[indices[-1]].pitch < start_pitch:
                    indices.pop()

        expected_before = len(pattern_pitches(family, match.start_pitch, match.octaves))
        expected_now = len(pattern_pitches(family, start_pitch, octaves))
        confidence = min((match.confidence * expected_before + added) / expected_now, 1.0)
        settled.append(
            replace(
                match,
                start_pitch=start_pitch,
                octaves=octaves,
                note_indices=tuple(indices),
                start_time=notes[indices[0]].onset,
                # A long-held last note must not pull in what was played over it.
                end_time=notes[indices[-1]].onset + min(notes[indices[-1]].duration, step),
                confidence=round(confidence, 4),
            )
        )

    settled = [match for match in settled if match.confidence >= _MIN_CONFIDENCE]
    settled.sort(key=lambda match: match.start_time)
    for position, (match, following) in enumerate(zip(settled, settled[1:])):
        if match.end_time >= following.start_time:
            last_onset = max(notes[index].onset for index in match.note_indices)
            settled[position] = replace(match, end_time=max(last_onset, following.start_time - 1.0))
    return settled


def _join_hands(notes: list[NoteEvent], matches: list[PatternMatch]) -> list[PatternMatch]:
    """Turn a drill doubled at the octave into one hands-together match.

    Each hand's line is recognized on its own -- sometimes both, sometimes only
    the cleaner one -- so the partner is looked for among the played notes, not
    among the other matches.
    """
    joined: list[PatternMatch] = []
    for match in sorted(matches, key=lambda match: -match.confidence):
        if any(
            other.hands_apart and match.start_time < other.end_time and other.start_time < match.end_time
            for other in joined
        ):
            continue  # the other hand of a drill already joined
        # The recognized line may hop between the hands, so look both ways.
        doubled = {
            distance: (_partner_notes(notes, match, distance), _partner_notes(notes, match, -distance))
            for distance in _HANDS_APART
        }
        distance, (above, below) = max(doubled.items(), key=lambda item: sum(map(len, item[1])))
        if len(above) + len(below) < _MIN_DOUBLED_SHARE * len(match.note_indices):
            joined.append(match)
            continue
        indices = sorted({*match.note_indices, *above, *below}, key=lambda index: notes[index].onset)
        tonics = [notes[index].pitch for index in indices if notes[index].pitch % 12 == match.tonic_pc]
        # From the left hand's root to the right hand's apex.
        octaves = (max(tonics) - min(tonics) - distance) // 12 if tonics else 0
        if octaves < 1:
            joined.append(match)
            continue
        joined.append(
            replace(
                match,
                start_pitch=min(tonics),
                octaves=octaves,
                hands_apart=distance,
                note_indices=tuple(indices),
                start_time=notes[indices[0]].onset,
                end_time=max(match.end_time, notes[indices[-1]].onset),
            )
        )
    return sorted(joined, key=lambda match: match.start_time)


def _partner_notes(notes: list[NoteEvent], match: PatternMatch, interval: int) -> set[int]:
    """Notes ``interval`` semitones away played along with the match's own."""
    first = notes[match.note_indices[0]].onset - _HANDS_WINDOW_MS
    last = notes[match.note_indices[-1]].onset + _HANDS_WINDOW_MS
    own = set(match.note_indices)
    by_pitch: dict[int, list[int]] = {}
    for index, note in enumerate(notes):
        if first <= note.onset <= last and index not in own:
            by_pitch.setdefault(note.pitch, []).append(index)
    found: set[int] = set()
    for own_index in match.note_indices:
        onset = notes[own_index].onset
        nearby = [
            (abs(notes[index].onset - onset), index)
            for index in by_pitch.get(notes[own_index].pitch + interval, ())
            if index not in found and abs(notes[index].onset - onset) <= _HANDS_WINDOW_MS
        ]
        if nearby:
            found.add(min(nearby)[1])
    return found


def _build_note_streams(notes: list[NoteEvent]) -> list[list[_StreamNote]]:
    """Reduce chord groups to up to two monophonic streams: lowest and highest.

    Reuses ``group_performance_chords`` rather than reimplementing grouping,
    since a human performance can roll a chord across an arbitrary span and
    that grouping already encodes the pitch-distinctness/adjacent-gap
    reasoning needed to tell a rolled chord from a fast run.

    A hands-together scale plays the same pattern in each hand roughly in
    unison, which a single-line reference can only match at ~0.5 Jaccard per
    chord (and is liable to miss the identification entirely). Scanning the
    lowest and highest note of each chord separately lets each hand's line
    be matched on its own, at full confidence, instead of matching neither
    hand well. When every chord is a singleton (the common single-line
    case) the two streams are identical by construction, so the second scan
    is skipped rather than doing the same work twice.
    """
    chords = group_performance_chords(notes)
    if not chords:
        return []

    def project(pick) -> list[_StreamNote]:
        result = []
        for chord in chords:
            note_index = pick(chord.note_indices, key=lambda idx: notes[idx].pitch)
            note = notes[note_index]
            result.append(
                _StreamNote(note_index=note_index, pitch=note.pitch, onset=note.onset, duration=note.duration)
            )
        return result

    low = project(min)
    high = project(max)
    if [note.note_index for note in low] == [note.note_index for note in high]:
        return [low]
    return [low, high]


def _scan_cycle(deltas: list[int], start: int, phase: int, cycle: tuple[int, ...]) -> tuple[int, int, int]:
    """Consume ``deltas`` from ``start`` following ``cycle`` cyclically from ``phase``.

    Tolerates a bounded number of one-note-dropped breaks (see
    ``_SKIP_COOLDOWN_NOTES``'s comment) by checking, whenever a delta doesn't
    match the single expected step, whether it instead matches the *sum* of
    the expected step and the one after it -- i.e. exactly the shape a
    chord-grouping fold produces, not an arbitrary wrong pitch. When it
    does, and enough plain matches have accumulated since the last tolerated
    fold, the phase is advanced by two instead of one and scanning
    continues; when it doesn't, the scan simply ends there, same as before
    this tolerance existed.

    Returns ``(cursor, matched, skipped)``: ``cursor`` is the first
    delta-index not consumed, ``matched`` counts positions that matched a
    single cycle step exactly, and ``skipped`` counts tolerated two-step
    folds -- kept separate (rather than merged into one count) so the caller
    can exclude ``skipped`` from a run's confidence-bearing ``matched_count``
    the same way a stitched-over wrong note already is.
    """
    cycle_length = len(cycle)
    cursor = start
    local_phase = phase
    matched = 0
    skipped = 0
    since_last_skip = _SKIP_COOLDOWN_NOTES  # first fold is always allowed (see docstring)
    while cursor < len(deltas):
        expected = cycle[local_phase]
        if deltas[cursor] == expected:
            cursor += 1
            local_phase = (local_phase + 1) % cycle_length
            matched += 1
            since_last_skip += 1
            continue

        next_phase = (local_phase + 1) % cycle_length
        combined_step = expected + cycle[next_phase]
        can_skip = since_last_skip >= _SKIP_COOLDOWN_NOTES and skipped < _MAX_SKIPS_PER_SCAN
        if deltas[cursor] == combined_step and can_skip:
            cursor += 1
            local_phase = (local_phase + 2) % cycle_length
            skipped += 1
            since_last_skip = 0
            continue

        break
    return cursor, matched, skipped


def _tonic_pc_for(pitch: int, phase: int, cycle: tuple[int, ...]) -> int:
    """Pitch class of the tonic implied by standing at ``pitch``, ``phase`` steps into ``cycle``.

    Works identically for an ascending or a descending phase reading: walking
    backward by the steps already taken (``sum(cycle[:phase])``) always lands
    on the anchor the cycle started from -- the tonic itself for
    ``ascending_cycle``, and the *apex* for ``descending_cycle``. Those two
    anchors are always the same pitch class (the apex is the tonic plus a
    whole number of octaves, by construction), so one formula covers both.
    """
    return (pitch - sum(cycle[:phase])) % 12


def _is_non_maximal_start(deltas: list[int], start: int, phase: int, cycle: tuple[int, ...]) -> bool:
    """Would extending this (start, phase) reading of ``cycle`` one note earlier also match?

    See ``_raw_runs`` for why two confirming steps (not one) are required,
    and why this same test is applied twice per position -- once for an
    ascending-phase reading, once for a descending-phase one -- rather than
    only ever checked against ``ascending_cycle``.
    """
    cycle_length = len(cycle)
    return (
        start > 1
        and deltas[start - 1] == cycle[(phase - 1) % cycle_length]
        and deltas[start - 2] == cycle[(phase - 2) % cycle_length]
    )


def _raw_runs(stream: list[_StreamNote], family: PatternFamily) -> list[_Run]:
    """Find every maximal delta-chain match of ``family`` within ``stream``.

    For each candidate (start position, starting cycle phase), ``_scan_cycle``
    greedily consumes deltas that follow ``ascending_cycle`` from that phase
    (tolerating a bounded number of dropped-note folds along the way), then
    -- once that stops matching, and only if it matched at least one note --
    tries to continue into exactly one turnaround: an optional repeated-apex
    note (delta 0; no cycle step is ever 0, since each sums to 12 semitones
    over nonzero steps, so a 0 delta can only mean a repeated top note)
    followed by ``descending_cycle`` from its own phase 0. This is tolerated
    regardless of ``family.repeat_apex`` because a human may or may not
    double the apex either way, even though the reference drills for a given
    family always pick one convention.

    Separately, the same (start, phase) pair is *also* tried as a
    descending-phase reading -- ``phase`` steps into ``descending_cycle``
    directly, with no ascending arm at all. This exists for positions that
    land inside an unrelated descending passage (there is no way to know
    that in advance; every position is tried both ways): an earlier version
    only ever attempted the ascending reading, and silently fell through to
    ``descending_cycle`` from a hardcoded phase 0 whenever the ascending arm
    matched zero notes -- treating "the ascending phase guess was wrong" as
    equivalent to "we are standing at the true apex," regardless of which of
    the 7 ascending phases had been guessed. That is a different claim for
    every phase value with no basis for any of them, and it manufactures a
    real, structurally-clean descending run (nothing wrong with the match
    itself) under up to 7 different fabricated tonics for the exact same
    span -- found by tracing a real practice take's D-major scale, part of
    which was instead reported as a 44-note stretch of a wholly unrelated
    take one full octave descent, one semitone away, that happened to be
    playing at the time. Trying descending phases explicitly, the same way
    ascending ones are tried, replaces that guess with the same kind of
    verified search: only the genuinely correct descending phase extends
    anywhere near that far, and the rest are cut short by
    ``matched_count < 2`` like any other wrong guess.

    Trying every (start, phase) pair is what keeps this a simple bounded
    scan rather than a suffix automaton, but naively doing so is quadratic:
    a genuine N-note run would otherwise be rediscovered, and rescanned to
    completion, from every one of its own interior notes. A position/phase
    pair is skipped when the *two* deltas just behind it are already
    consistent with that phase's preceding two steps (``_is_non_maximal_start``)
    -- i.e. it is not the true start of anything, since a scan beginning
    earlier already covers it. Requiring two confirming steps rather than
    one matters now that runs can end abruptly at an arbitrary boundary (the
    start of a wholly unrelated take spliced right before this one in the
    same recording): a *single* coincidental matching delta from that
    unrelated material is common enough to otherwise prune away the true,
    correctly-anchored start in favour of one contaminated by a foreign
    note; two coincidental matching deltas in a row from unrelated material
    is rare enough not to worry about. This still prunes the search back to
    (almost all) genuinely maximal runs, keeping the
    O(N * cycle_length) behaviour ``detect_patterns`` relies on.

    Phase (rather than just start position) matters because a stitched
    fragment that begins partway through a run -- e.g. right after a wrong
    note, mid-scale -- starts at whatever cycle phase that scale degree
    implies, not at phase 0. Tracking phase lets ``tonic_pc`` be recovered
    correctly for such a fragment (see ``_tonic_pc_for``), which is what lets
    ``_stitch_runs`` recognize it belongs with the fragment before the wrong
    note.
    """
    if len(stream) < 2:
        return []

    pitches = [note.pitch for note in stream]
    deltas = [pitches[index + 1] - pitches[index] for index in range(len(pitches) - 1)]
    ascending = family.ascending_cycle
    descending = family.descending_cycle
    cycle_length = len(ascending)

    seen: set[tuple[int, int, int]] = set()
    runs: list[_Run] = []
    for start in range(len(stream)):
        for phase in range(cycle_length):
            if not _is_non_maximal_start(deltas, start, phase, ascending):
                cursor, ascending_matched, ascending_skipped = _scan_cycle(deltas, start, phase, ascending)
                if ascending_matched > 0:
                    descend_from = cursor
                    if descend_from < len(deltas) and deltas[descend_from] == 0:
                        descend_from += 1

                    end, _descending_matched, descending_skipped = _scan_cycle(deltas, descend_from, 0, descending)

                    total_skipped = ascending_skipped + descending_skipped
                    matched_count = (end - start + 1) - total_skipped
                    if matched_count >= 2:
                        tonic_pc = _tonic_pc_for(stream[start].pitch, phase, ascending)
                        key = (start, end, tonic_pc)
                        if key not in seen:
                            seen.add(key)
                            runs.append(
                                _Run(
                                    family=family,
                                    tonic_pc=tonic_pc,
                                    start=start,
                                    end=end,
                                    matched_count=matched_count,
                                    fragment_count=1,
                                )
                            )

            if not _is_non_maximal_start(deltas, start, phase, descending):
                end, descending_matched, descending_skipped = _scan_cycle(deltas, start, phase, descending)
                matched_count = (end - start + 1) - descending_skipped
                if descending_matched > 0 and matched_count >= 2:
                    tonic_pc = _tonic_pc_for(stream[start].pitch, phase, descending)
                    key = (start, end, tonic_pc)
                    if key not in seen:
                        seen.add(key)
                        runs.append(
                            _Run(
                                family=family,
                                tonic_pc=tonic_pc,
                                start=start,
                                end=end,
                                matched_count=matched_count,
                                fragment_count=1,
                            )
                        )
    return runs


def _select_disjoint_cover(runs: list[_Run]) -> list[_Run]:
    """Pick the non-overlapping subset of same-tonic runs with the most total matched notes.

    ``_raw_runs`` deliberately over-generates: real tonal material is full of
    ordinary stepwise motion that coincidentally satisfies a family's cycle
    for a handful of notes at a time, from several different starting
    phases, and those candidates overwhelmingly concentrate on whatever
    tonic (or two) the piece is actually in. A first version of this
    function sorted candidates by length and rejected anything overlapping
    an already-kept one with a linear ``any(...)`` scan per candidate --
    correct, but quadratic in how many same-tonic candidates survive, which
    is exactly what real repertoire produces in bulk (profiled: a several
    thousand-note piece spent the overwhelming majority of ``detect_patterns``
    here, 27x the time for 10x the notes instead of the intended near-linear
    behaviour).

    This is the standard weighted-interval-scheduling DP instead: sort by
    end position, and for each run in order use binary search (the ends
    array is sorted by construction) to find the best total achievable using
    only runs that end before it starts, giving O(k log k) for k same-tonic
    candidates rather than O(k^2) -- with the added benefit of being
    *optimal* (maximum total matched notes) rather than merely greedy, so two
    genuinely separate real occurrences of the same tonic's pattern are both
    kept even when a spurious long-but-lower-total candidate overlaps one of
    them.

    This does mean the single longest candidate for a given span always wins
    here, even when it is one contaminating note away from being rejected by
    ``_match_from_run``'s ``start_pitch == observed minimum`` guard while a
    slightly shorter, cleanly-anchored alternative also exists (a real
    practice take can bleed one note backward from an unrelated adjacent
    take spliced right before it in the same recording, coincidentally
    extending a match by exactly one note). Deliberately not fixed here: an
    earlier attempt to have this function anticipate that downstream
    rejection (favoring "will end up valid" over "matches the most notes")
    made a *different* class of run win for the wrong reason -- a short,
    anchor-passing interior fragment is trivially easy to manufacture from
    any long real scale, since the scale passes back through its own tonic
    pitch class every octave, so many small fragments would out-``sum`` one
    true long run under any per-run bonus. ``_match_from_run`` repairs the
    contaminated-edge case directly instead, by trimming the offending note
    rather than rejecting outright -- see its docstring.
    """
    if not runs:
        return []

    ordered = sorted(runs, key=lambda run: run.end)
    ends = [run.end for run in ordered]
    count = len(ordered)
    # best_total[i] is the best achievable total matched_count using only
    # ordered[:i]; take[i] records whether ordered[i] was used to reach it,
    # so the selected subset can be recovered by backtracking afterwards.
    best_total = [0] * (count + 1)
    take = [False] * count
    for index, run in enumerate(ordered):
        # Every run before this insertion point ends strictly before
        # run.start (ends[:index] is sorted, since ordered is), i.e. is a
        # legal predecessor to combine with this run.
        predecessor_count = bisect.bisect_left(ends, run.start, 0, index)
        include_total = run.matched_count + best_total[predecessor_count]
        if include_total > best_total[index]:
            best_total[index + 1] = include_total
            take[index] = True
        else:
            best_total[index + 1] = best_total[index]

    selected: list[_Run] = []
    cursor = count
    while cursor > 0:
        if take[cursor - 1]:
            run = ordered[cursor - 1]
            selected.append(run)
            cursor = bisect.bisect_left(ends, run.start, 0, cursor - 1)
        else:
            cursor -= 1
    selected.reverse()
    return selected


def _stitch_runs(raw_runs: list[_Run], family: PatternFamily) -> list[_Run]:
    """Merge same-tonic runs separated by a small gap into one run.

    Mirrors ``DTWSequenceAligner``'s ``seed_window_stitch_chords`` idea: a
    real occurrence can have one interior patch that doesn't verify (there, a
    grouping mismatch; here, a wrong note), splitting what should be one
    match into two fragments that individually undershoot
    ``family.min_run_notes``. Bridging a small gap between them recovers the
    whole thing as a single, correctly-scored match instead of losing it (or
    double-counting it as two separate weak matches).

    Runs first, per tonic, so overlapping/nested hypotheses from
    ``_raw_runs`` (the same real run rediscovered from a different starting
    phase, or a short coincidental match interior to it) don't produce
    nonsensical bridge candidates -- only ``_select_disjoint_cover``'s clean,
    non-overlapping cover of each tonic's positions ever reaches the gap
    check.
    """
    if not raw_runs:
        return []

    by_tonic: dict[int, list[_Run]] = {}
    for run in raw_runs:
        by_tonic.setdefault(run.tonic_pc, []).append(run)

    stitched: list[_Run] = []
    for tonic_pc, group in by_tonic.items():
        reduced = _select_disjoint_cover(group)

        for run in reduced:
            if stitched and stitched[-1].tonic_pc == tonic_pc:
                previous = stitched[-1]
                gap = run.start - previous.end - 1
                eligible = (
                    previous.matched_count >= _STITCH_MIN_FRAGMENT_NOTES
                    and run.matched_count >= _STITCH_MIN_FRAGMENT_NOTES
                )
                if eligible and 0 <= gap <= _STITCH_GAP_NOTES:
                    stitched[-1] = _Run(
                        family=family,
                        tonic_pc=tonic_pc,
                        start=previous.start,
                        end=run.end,
                        matched_count=previous.matched_count + run.matched_count,
                        fragment_count=previous.fragment_count + run.fragment_count,
                    )
                    continue
            stitched.append(run)
    return stitched


def _has_turnaround(span: list[_StreamNote]) -> bool:
    """A drill goes up and comes back down; real music mostly just goes one way.

    Checked as "the span's pitch maximum is achieved by neither its first nor
    its last note" -- phrased as a pitch comparison rather than locating the
    argmax index so a repeated-apex tie (or any other coincidental repeat of
    the max at the edges) can't make an all-ascending or all-descending run
    look like it turned around. This is a hard, family-independent rule (not
    a ``PatternFamily`` flag) precisely because it has nothing to do with
    which family matched: measured across the full 64-file reference
    library, requiring both this and ``family.min_octaves`` together is what
    collapses 257 repertoire false positives (from otherwise-plausible
    scalar/arpeggiated *stretches* of real music, which routinely run long
    enough and octave-wide enough on their own) down to 2, without losing a
    single one of the 37 genuine drill files.
    """
    max_pitch = max(note.pitch for note in span)
    return span[0].pitch < max_pitch and span[-1].pitch < max_pitch


def _match_from_run(stream: list[_StreamNote], run: _Run) -> PatternMatch | None:
    """Derive a ``PatternMatch``'s parameters from a stitched run's span.

    ``start_pitch`` is reconstructed as the tonic-pitch-class note at or
    below the run's lowest note (rather than just using the lowest note
    directly), so a fragment that happens to start mid-pattern still
    resolves onto the same absolute anchor a full performance of the same
    drill would -- required for the round trip against
    ``synthesize_pattern_notes`` to hold exactly. ``octaves`` is then the
    realised pitch extent above that anchor, and ``confidence`` compares the
    delta-verified note count against what a from-scratch synthesis of that
    exact (family, start_pitch, octaves) would contain, so a bridged wrong
    note (counted in the span but not in ``matched_count``) is reflected as
    less than perfect confidence.

    Three hard rejections happen here, after the cheap ``min_run_notes``
    check but before anything else, because these are what actually keep
    this out of real repertoire (``min_run_notes`` alone does not: a short
    passage's confidence is computed against its own derived extent, so it
    scores ~1.0 by construction regardless of how short it is):

    - ``_has_turnaround`` (before ``octaves`` is even computed, since a
      one-directional run's "derived extent" is a meaningless quantity to
      reject on in the first place).
    - ``family.min_octaves``.
    - ``start_pitch`` must actually have been played, i.e. equal the run's
      *observed* minimum pitch, not merely be inferred to lie at or below
      it. The major scale's own cycle repeats the value 2 three times, so a
      wrong starting phase can ride along a genuine scale for nearly its
      entire length before finally diverging (and ``_stitch_runs`` then
      bridges over that divergence, same as it would a real wrong note) --
      producing a same-span, wrong-tonic "match" whose extrapolated
      ``start_pitch`` sits below anything actually played, inflating
      ``octaves`` past ``min_octaves`` for a run that never really reached
      that far. Caught directly: found via a synthetic 3-octave scale (below
      ``min_octaves``, and so correctly unmatched under its true tonic)
      that was nonetheless reported under a fabricated neighboring key
      before this check existed. A run built by an honest ascent from its
      own tonic never trips this, since its lowest note always *is* that
      tonic; only a phase-shifted misreading of someone else's run can.

    Before that last check is applied, a small, bounded number of notes are
    trimmed from whichever edge of the span is holding the offending
    minimum (see ``_MAX_ANCHOR_TRIM``): a real practice take can splice
    right up against an unrelated adjacent take in the same recording, and
    ``_raw_runs`` occasionally rides one note across that boundary by
    coincidence (its delta into the true tonic happens to match this
    family's cycle) -- one contaminating note at the very edge, not an
    interior problem. Rejecting outright would lose the whole match even
    though the genuine run is right there, one note in; ``_select_disjoint_cover``
    can't fix this by choosing differently; a short interior fragment
    trivially satisfies the anchor check too, since a real scale passes back
    through its own tonic pitch class every octave), so trimming the actual
    contaminated edge, right here, is the targeted fix. Bailing out (rather
    than trimming further) the moment the offending minimum is *interior*
    rather than at an edge, since that is a structural mismatch trimming
    cannot repair, not a splice artifact.
    """
    if run.matched_count < run.family.min_run_notes:
        return None

    span = stream[run.start : run.end + 1]
    if not _has_turnaround(span):
        return None

    start_index, end_index, matched_count = run.start, run.end, run.matched_count
    for _ in range(_MAX_ANCHOR_TRIM):
        if end_index - start_index + 1 <= 2:
            break
        span = stream[start_index : end_index + 1]
        min_pitch = min(note.pitch for note in span)
        if min_pitch - ((min_pitch - run.tonic_pc) % 12) == min_pitch:
            break
        if span[0].pitch == min_pitch:
            start_index += 1
            matched_count -= 1
        elif span[-1].pitch == min_pitch:
            end_index -= 1
            matched_count -= 1
        else:
            break

    span = stream[start_index : end_index + 1]
    if not _has_turnaround(span) or matched_count < run.family.min_run_notes:
        return None

    min_pitch = min(note.pitch for note in span)
    max_pitch = max(note.pitch for note in span)
    start_pitch = min_pitch - ((min_pitch - run.tonic_pc) % 12)
    if start_pitch != min_pitch:
        return None
    octaves = max(1, round((max_pitch - start_pitch) / 12))
    if octaves < run.family.min_octaves:
        return None

    expected_notes = len(pattern_pitches(run.family, start_pitch, octaves))
    confidence = min(max(matched_count / expected_notes, 0.0), 1.0) if expected_notes else 0.0

    return PatternMatch(
        family=run.family.name,
        tonic_pc=run.tonic_pc,
        start_pitch=start_pitch,
        octaves=octaves,
        note_indices=tuple(note.note_index for note in span),
        start_time=min(note.onset for note in span),
        end_time=max(note.onset + note.duration for note in span),
        confidence=round(confidence, 4),
    )


def _resolve_overlaps(candidates: list[tuple[PatternMatch, int]]) -> list[PatternMatch]:
    """Keep the more solidly-supported match wherever two candidates share a note.

    Ties can arise legitimately (the same true run recovered from more than
    one starting phase, or the low/high streams of a hands-together passage
    that happens to be in unison rather than an octave apart), and greedily
    accepting by descending confidence and rejecting anything that overlaps
    an already-accepted match is the same pattern ``_dedupe_overlapping_boundaries``
    uses in ``dtw_aligner.py`` -- but confidence alone isn't a safe primary
    key here the way it is there: two closely related keys (e.g. Ab/Eb
    major, sharing 6 of 7 scale degrees) can both explain one real take with
    comparable, sometimes even inverted, confidence. What actually tells
    them apart is ``fragment_count`` (see ``_Run``) -- the correct key is
    ordinarily one clean scan or a single wrong-note stitch, while the
    incorrect one, sharing most of the same notes but not all, only reaches
    a comparable ``matched_count`` by chaining together several short
    coincidental pieces. Sorting on ``fragment_count`` first, confidence
    only as a tie-break within equally-fragmented candidates, is what
    recovers the correct key in that case (found and verified against a
    real practice take's Ab-major scale, which an Eb-major misreading of
    the same notes -- 5 stitched fragments against Ab's 1 -- otherwise won
    on raw confidence).
    """
    if not candidates:
        return []

    ordered = sorted(candidates, key=lambda item: (item[1], -item[0].confidence, item[0].start_time))
    selected: list[PatternMatch] = []
    claimed: set[int] = set()
    for candidate, _fragment_count in ordered:
        indices = set(candidate.note_indices)
        if indices & claimed:
            continue
        claimed |= indices
        selected.append(candidate)
    return sorted(selected, key=lambda match: match.start_time)

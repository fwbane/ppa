"""Tests for interval-pattern detection (``app.alignment.pattern_matching``).

Style follows ``tests/test_aligner.py``: hand-built ``NoteEvent`` sequences for
the synthetic cases, plus a real-MIDI check (skipped if the data directory
isn't present) for the false-positive guard against actual repertoire.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.alignment.pattern_catalog import FAMILIES, MAJOR_ARP, MAJOR_SCALE, PatternMatch
from app.alignment.pattern_matching import _join_hands, detect_patterns, pattern_pitches, synthesize_pattern_notes
from app.db.models import Base, PracticeSession
from app.schemas.note import NoteEvent
from app.services.practice_ingestion_service import analyze_practice
from app.services.midi_processor import MidiProcessor
from app.services.score_import import import_score

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PERFORMANCE_DIR = (BACKEND_ROOT / ".." / "data" / "performance").resolve()
BACH_PRELUDE1 = (BACKEND_ROOT / ".." / "data" / "scores" / "bach_wtc1_Prelude1.mxl").resolve()
SCALES_TAKE = PERFORMANCE_DIR / "20241004_scales.mid"


def _note(note_id: str, pitch: int, onset: float, duration: float = 400.0, velocity: int = 90) -> NoteEvent:
    return NoteEvent(note_id=note_id, pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def test_round_trip_recovers_every_tonic_for_both_families():
    """Every (tonic pitch class, family) combination round-trips exactly.

    This is the core correctness property: ``synthesize_pattern_notes`` then
    ``detect_patterns`` must recover the exact parameters that generated the
    notes, with perfect confidence, for all 12 keys -- not just C, which
    would hide an off-by-one in the phase/tonic-pc arithmetic that happens
    to cancel out at phase 0 relative to itself.
    """
    for tonic_pc in range(12):
        start_pitch = 24 + tonic_pc  # low anchor (C1 + pc), well clear of MIDI range edges
        for family in FAMILIES:
            notes = synthesize_pattern_notes(family, start_pitch, family.canonical_octaves)
            matches = detect_patterns(notes)
            assert len(matches) == 1, (family.name, tonic_pc, matches)
            match = matches[0]
            assert match.family == family.name
            assert match.tonic_pc == tonic_pc
            assert match.start_pitch == start_pitch
            assert match.octaves == family.canonical_octaves
            assert match.confidence == pytest.approx(1.0)
            assert match.note_indices == tuple(range(len(notes)))


def test_transposition_invariance_a_major_vs_bb_major_scale():
    """A-major and Bb-major differ only in tonic/start pitch, same family."""
    a_notes = synthesize_pattern_notes(MAJOR_SCALE, 21, MAJOR_SCALE.canonical_octaves)  # A0
    bb_notes = synthesize_pattern_notes(MAJOR_SCALE, 22, MAJOR_SCALE.canonical_octaves)  # Bb0

    (a_match,) = detect_patterns(a_notes)
    (bb_match,) = detect_patterns(bb_notes)

    assert a_match.family == bb_match.family == MAJOR_SCALE.name
    assert a_match.tonic_pc == 9  # A
    assert bb_match.tonic_pc == 10  # Bb
    assert a_match.start_pitch == 21
    assert bb_match.start_pitch == 22


def test_octave_invariance_same_scale_one_octave_apart():
    """A-major scale starting at MIDI 21 (A0) and MIDI 33 (A1) both detect cleanly.

    This is the case motivating the whole rewrite: today the user needs a
    hand-authored MIDI file per start-octave. Detection has to work
    identically regardless of which octave the drill happens to start in.
    """
    low_notes = synthesize_pattern_notes(MAJOR_SCALE, 21, MAJOR_SCALE.canonical_octaves)
    high_notes = synthesize_pattern_notes(MAJOR_SCALE, 33, MAJOR_SCALE.canonical_octaves)

    (low_match,) = detect_patterns(low_notes)
    (high_match,) = detect_patterns(high_notes)

    assert low_match.tonic_pc == high_match.tonic_pc == 9  # both A
    assert low_match.start_pitch == 21
    assert high_match.start_pitch == 33
    assert low_match.confidence == pytest.approx(1.0)
    assert high_match.confidence == pytest.approx(1.0)


def test_one_wrong_note_stitches_into_a_single_lower_confidence_match():
    """A single interior wrong note breaks the delta chain in two places but
    still yields one stitched match, not two fragments (each of which would
    likely fall below ``min_run_notes`` on its own) and not zero.
    """
    notes = synthesize_pattern_notes(MAJOR_SCALE, 24, MAJOR_SCALE.canonical_octaves)  # C1: leaves room for 6 octaves up
    corrupted_index = 20  # well inside the ascending arm, far from both endpoints and the apex
    notes = list(notes)
    notes[corrupted_index] = notes[corrupted_index].model_copy(
        update={"pitch": notes[corrupted_index].pitch + 6}  # tritone bump: won't coincidentally match either cycle
    )

    matches = detect_patterns(notes)

    assert len(matches) == 1
    match = matches[0]
    assert match.family == MAJOR_SCALE.name
    assert match.tonic_pc == 0
    assert match.start_pitch == 24
    assert match.octaves == MAJOR_SCALE.canonical_octaves
    assert 0.0 < match.confidence < 1.0
    # The stitched span still covers the whole run, including the wrong note itself.
    assert match.note_indices == tuple(range(len(notes)))


def test_truncated_run_reports_the_realised_octave_count():
    """5 octaves of a 6-octave scale (a full up-and-down take, just shorter than
    canonical) yields octaves == 5.

    Simulates a performer who did a complete round trip but over fewer
    octaves than the canonical drill -- unlike a plain prefix (see
    ``test_one_directional_run_does_not_match``), this still turns around,
    so it exercises the max/min-pitch octave-rounding path for a genuine,
    accepted, non-canonical-extent match.
    """
    notes = synthesize_pattern_notes(MAJOR_SCALE, 24, 5)

    matches = detect_patterns(notes)

    assert len(matches) == 1
    match = matches[0]
    assert match.family == MAJOR_SCALE.name
    assert match.tonic_pc == 0
    assert match.start_pitch == 24
    assert match.octaves == 5
    assert match.confidence == pytest.approx(1.0)


def test_one_directional_run_does_not_match():
    """A one-directional 6-octave ascending run (stopped before ever turning
    around) must NOT match, however long or wide it is.

    This is the rule that actually keeps real repertoire out: a passage that
    only ever moves in one direction (as opposed to a drill, which always
    rises to an apex and comes back down) is not a scale/arpeggio drill no
    matter how many octaves or notes it covers -- see ``_has_turnaround``.
    Before this rule existed, exactly this shape (an ascending-only prefix
    of a full scale) was accepted with a rounded-down octave count; it must
    now be rejected outright regardless of length.
    """
    full_notes = synthesize_pattern_notes(MAJOR_SCALE, 24, MAJOR_SCALE.canonical_octaves)
    steps_per_octave = len(MAJOR_SCALE.ascending_cycle)
    ascending_only = full_notes[: 3 * steps_per_octave + 1]  # ascending prefix through the 3rd-octave apex, no descent

    assert detect_patterns(ascending_only) == []


def test_short_up_and_down_run_below_min_octaves_does_not_match():
    """A genuine up-and-down run spanning fewer than ``min_octaves`` (4) must
    NOT match, even though it clearly turns around.

    3 octaves up and back down is exactly the kind of shape real repertoire
    (broken-chord figuration, scalar passagework) produces all the time --
    ``min_octaves`` exists specifically to hold the line there, and nothing
    about a genuine turnaround should be allowed to substitute for it.
    """
    notes = synthesize_pattern_notes(MAJOR_SCALE, 24, 3)

    assert detect_patterns(notes) == []


def test_no_match_for_short_incidental_scalar_figure():
    """An 8-note scalar figure is below ``min_run_notes`` for every family and must not match."""
    pitches = [50, 52, 54, 55, 57, 59, 61, 62]  # one full major-scale octave, ascending only
    notes = [_note(f"n-{i}", pitch, onset=i * 300.0) for i, pitch in enumerate(pitches)]

    assert detect_patterns(notes) == []


@pytest.mark.skipif(not BACH_PRELUDE1.is_file(), reason="score not present")
def test_no_false_positive_against_bach_prelude1():
    """Real repertoire (Bach WTC1 Prelude 1, continuous broken-chord figuration)
    must not be claimed as a scale/arpeggio drill.

    This file is exactly what motivated ``family.min_octaves`` and
    ``_has_turnaround``: Prelude 1's own motif (C4 E4 G4 C5 E5, i.e. a broken
    chord) briefly satisfies MAJOR_ARP's (4,3,5) ascending cycle for a few
    notes at a time, and ``min_run_notes`` alone does not stop it (a short
    passage's confidence is computed against its own derived extent, so it
    scores ~1.0 by construction regardless of length -- see the module
    docstring). ``min_octaves`` plus a hard turnaround requirement is what
    actually rules this out, and this test is checked against the real file
    rather than only synthetic cases specifically because that combination
    was tuned against, and needs to keep working against, real repertoire.
    """
    notes = import_score(BACH_PRELUDE1.read_bytes()).notes

    matches = detect_patterns(notes)

    assert matches == [], f"unexpected pattern match(es) in Bach WTC1 Prelude 1: {matches}"


def _hands_together(apart: int, late_ms: float = 0.0, drop: tuple[int, ...] = ()):
    lower = synthesize_pattern_notes(MAJOR_SCALE, 24, MAJOR_SCALE.min_octaves)
    return [n.model_copy(update={"note_id": f"low-{i}"}) for i, n in enumerate(lower)] + [
        n.model_copy(update={"note_id": f"high-{i}", "pitch": n.pitch + apart, "onset": n.onset + late_ms})
        for i, n in enumerate(lower)
        if i not in drop
    ]


@pytest.mark.parametrize("apart", [12, 24])
@pytest.mark.parametrize("late_ms", [0.0, 25.0])
def test_hands_together_is_one_drill(apart, late_ms):
    notes = _hands_together(apart, late_ms)
    (match,) = detect_patterns(notes)
    assert (match.start_pitch, match.hands_apart, match.tonic_pc) == (24, apart, 0)
    assert match.confidence == pytest.approx(1.0)
    assert len(match.note_indices) == len(notes)


def test_hands_together_with_slips_in_one_hand():
    (match,) = detect_patterns(_hands_together(12, 10.0, drop=(5, 13, 22, 31, 40)))
    assert (match.start_pitch, match.hands_apart) == (24, 12)


def test_hands_joined_when_the_recognized_line_hops_between_them():
    """Three octaves per hand, read as one line from the left hand's root over
    the right hand's apex."""
    lower = synthesize_pattern_notes(MAJOR_ARP, 45, 3)
    notes = [
        note.model_copy(update={"pitch": note.pitch + hand * 12, "onset": note.onset + hand * 15.0})
        for note in lower
        for hand in (0, 1)
    ]
    line = tuple(2 * i + (1 if 3 <= i < len(lower) - 3 else 0) for i in range(len(lower)))
    hopping = PatternMatch(
        family=MAJOR_ARP.name,
        tonic_pc=9,
        start_pitch=45,
        octaves=4,
        note_indices=line,
        start_time=notes[line[0]].onset,
        end_time=notes[line[-1]].onset,
        confidence=0.8,
    )
    (joined,) = _join_hands(notes, [hopping])
    assert (joined.start_pitch, joined.octaves, joined.hands_apart) == (45, 3, 12)
    assert len(joined.note_indices) == len(notes)


def test_one_hand_alone_is_not_hands_together():
    (match,) = detect_patterns(synthesize_pattern_notes(MAJOR_SCALE, 24, MAJOR_SCALE.min_octaves))
    assert match.hands_apart == 0


def test_hands_together_drill_is_scored_with_the_gap_between_hands():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        practice = PracticeSession(filename="x.mid", duration_ms=1.0)
        db.add(practice)
        db.flush()
        analyze_practice(db, practice=practice, notes=_hands_together(12, 25.0))
        (segment,) = practice.segments
        stats = segment.aggregate_stats
    assert stats["accuracy_percent"] == 100.0
    assert (stats["hand_gap_ms"], stats["hand_lag_ms"]) == (25.0, 25.0)  # right hand later
    assert stats["avg_togetherness"] == pytest.approx(0.75)


def test_major_arp_round_trip_confidence_and_min_run_notes():
    """Sanity check that MAJOR_ARP (no repeat-apex, shorter min_run_notes) also round-trips."""
    notes = synthesize_pattern_notes(MAJOR_ARP, 60, MAJOR_ARP.canonical_octaves)
    (match,) = detect_patterns(notes)
    assert match.family == MAJOR_ARP.name
    assert match.tonic_pc == 0
    assert match.start_pitch == 60
    assert match.octaves == MAJOR_ARP.canonical_octaves
    assert match.confidence == pytest.approx(1.0)


@pytest.mark.skipif(not SCALES_TAKE.is_file(), reason="real MIDI performance data not present")
def test_recovers_all_twelve_scales_from_a_real_practice_take():
    """A real recording of all 12 major scales, played chromatically C to B
    back-to-back (``alignment_eval/manifest.yaml``'s ground truth for this
    file), must be recognized as 12 distinct scales, one per pitch class,
    each spanning its full 6 octaves.

    This is the recall counterpart to the false-positive guard above, and
    is exactly what motivated ``_scan_cycle``'s dropped-note tolerance, the
    two-step backward-pruning fix, the descending-phase search in
    ``_raw_runs``, ``_STITCH_MIN_FRAGMENT_NOTES``, and ``fragment_count``-based
    overlap resolution: a real take breaks the exact delta chain far more
    often than a synthesized one (chord-grouping folds, actual wrong notes,
    fumbles clustered near a high apex, closely-related-key ambiguity), and
    recall on this file regressed to as low as 2 of 12 at intermediate
    points while this was being fixed.
    """
    notes = MidiProcessor(str(SCALES_TAKE)).extract_notes()

    matches = detect_patterns(notes)
    scale_matches = [match for match in matches if match.family == MAJOR_SCALE.name]

    tonics_found = sorted({match.tonic_pc for match in scale_matches})
    assert tonics_found == list(range(12)), (len(scale_matches), tonics_found)
    for match in scale_matches:
        assert match.octaves == 6


def _played(pitches: list[int], step: float = 110.0, start: float = 0.0) -> list[NoteEvent]:
    return [
        NoteEvent(note_id=str(i), pitch=p, onset=start + i * step, duration=step, velocity=70)
        for i, p in enumerate(pitches)
    ]


_C2_ARP = pattern_pitches(MAJOR_ARP, 36, 4)


def test_drill_with_one_messy_half_is_still_detected():
    """Every slip breaks the interval chain; the climb here never has three
    clean notes in a row, the descent is clean."""
    climb = [36, 40, 41, 43, 48, 50, 52, 55, 57, 60, 64, 65, 67, 72, 74, 76, 79]
    matches = detect_patterns(_played(climb + _C2_ARP[12:]))
    assert [(m.family, m.start_pitch, m.octaves) for m in matches] == [("major_arp", 36, 4)]
    assert matches[0].start_time == 0.0


def test_back_to_back_drills_keep_their_last_note_and_do_not_overlap():
    first = _played(_C2_ARP)
    second = _played([p + 1 for p in _C2_ARP], start=first[-1].onset + 13.0)
    one, two = detect_patterns(first + second)
    assert one.note_indices[-1] == len(first) - 1
    assert first[-1].onset <= one.end_time < two.start_time == second[0].onset


def test_long_held_last_note_does_not_extend_the_drill():
    notes = _played(_C2_ARP)
    notes[-1] = notes[-1].model_copy(update={"duration": 3000.0})
    (match,) = detect_patterns(notes)
    assert match.end_time <= notes[-1].onset + 111.0


def test_drill_is_named_after_its_starting_note_when_it_descends_further():
    climb_and_back = pattern_pitches(MAJOR_ARP, 48, 4)
    matches = detect_patterns(_played(climb_and_back + [43, 40, 36]))
    assert [(m.start_pitch, m.octaves) for m in matches] == [(48, 4)]


def test_clean_descent_alone_is_not_a_drill():
    assert detect_patterns(_played(_C2_ARP[12:])) == []

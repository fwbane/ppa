"""Interval-pattern definitions for scale/arpeggio drills.

Scales and arpeggios are exactly characterised by their *relative* interval
sequence, not by absolute pitch: every major scale is ``[2,2,1,2,2,2,1]``
repeating, every major triad arpeggio is ``[4,3,5]``. Defining them that way
collapses key, start-octave and hand into parameters of one pattern instead of
one hand-authored MIDI file per combination.

This module is the shared contract between the detector
(``app.alignment.pattern_matching``) and the DB-side resolver
(``app.services.pattern_reference_service``). It holds pure data only -- no
MIDI knowledge, no note synthesis, no persistence.
"""

from __future__ import annotations

from dataclasses import dataclass

# Every drill reference in the library was generated on a fixed even grid:
# 125ms per note, duration 125ms, velocity 88 (verified against the stored
# reference_notes rows for C_major_scale and A_major_arp_rh). Synthesized
# references reuse it so a materialized pattern reproduces a legacy row's
# notes exactly.
GRID_MS = 125.0
NOTE_DURATION_MS = 125.0
VELOCITY = 88

_PITCH_CLASS_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")


@dataclass(frozen=True)
class PatternFamily:
    """One class of drill, defined by its ascending interval cycle."""

    name: str
    # Semitone steps of one ascending period. Sums to 12 (one octave).
    ascending_cycle: tuple[int, ...]
    # Kept explicit rather than derived so an asymmetric family (melodic
    # minor, which differs going down) can be added without reshaping this.
    descending_cycle: tuple[int, ...]
    # Octave span a freshly materialized reference is generated at, matching
    # the extent of the existing hand-authored files.
    canonical_octaves: int
    # Shortest accepted run, in notes. A cheap early reject only -- the real
    # discriminator is min_octaves below.
    min_run_notes: int
    # Shortest accepted run measured in *octaves spanned*, which is what
    # actually separates a drill from tonal music that happens to move
    # scalewise or through a broken chord. Measured over the full reference
    # library: accepting any span (>=1 octave) yields 257 matches across 26
    # of 27 repertoire files -- Bach's WTC1 Prelude 1 is built from broken
    # triads, so a 1-octave "major arpeggio" is a genuine description of it
    # and no amount of confidence tuning can help, because confidence is
    # computed against the derived extent and so is ~1.0 for a short match
    # by construction. Requiring 4 octaves *and* a turnaround (see
    # _run_has_turnaround) drops that to 2 false positives library-wide
    # while still detecting all 37 drill files. Note this leaves no partial
    # credit for the arpeggios, whose canonical extent is also 4: a student
    # who stops after 3 octaves of an arp is not detected. Relaxing to 3
    # brings back 9 repertoire false positives, so the strict floor is the
    # better trade until real data shows otherwise.
    min_octaves: int
    # True when the apex note is played twice at the turnaround (the scale
    # files do: ... 95, 96, 96, 95 ...); False when it is not (the arp files).
    repeat_apex: bool
    # How long the two structurally long notes -- the apex and the final note
    # -- are held. The scale drills sit on each for 750ms (6 grid steps), and
    # the apex hold shifts the whole descent accordingly; the arp drills stay
    # on the even grid throughout (hold == one grid step, i.e. no effect).
    hold_ms: float
    label: str

    def display_name(self, tonic_pc: int) -> str:
        return f"{_PITCH_CLASS_NAMES[tonic_pc % 12]} {self.label}"


def _descending(cycle: tuple[int, ...]) -> tuple[int, ...]:
    return tuple(-step for step in reversed(cycle))


_MAJOR_SCALE_CYCLE = (2, 2, 1, 2, 2, 2, 1)
_MAJOR_ARP_CYCLE = (4, 3, 5)

MAJOR_SCALE = PatternFamily(
    name="major_scale",
    ascending_cycle=_MAJOR_SCALE_CYCLE,
    descending_cycle=_descending(_MAJOR_SCALE_CYCLE),
    canonical_octaves=6,
    min_run_notes=15,
    min_octaves=4,
    repeat_apex=True,
    hold_ms=750.0,
    label="major scale",
)

MAJOR_ARP = PatternFamily(
    name="major_arp",
    ascending_cycle=_MAJOR_ARP_CYCLE,
    descending_cycle=_descending(_MAJOR_ARP_CYCLE),
    canonical_octaves=4,
    min_run_notes=7,
    min_octaves=4,
    repeat_apex=False,
    hold_ms=NOTE_DURATION_MS,
    label="major arpeggio",
)

FAMILIES: tuple[PatternFamily, ...] = (MAJOR_SCALE, MAJOR_ARP)
FAMILIES_BY_NAME: dict[str, PatternFamily] = {family.name: family for family in FAMILIES}


@dataclass(frozen=True)
class PatternMatch:
    """One detected occurrence of a pattern in a note sequence.

    ``note_indices`` index into the note list handed to the detector, so a
    caller can recover the matched notes (and hence the practice-global time
    span) without the detector knowing anything about segments.
    """

    family: str
    tonic_pc: int
    start_pitch: int
    octaves: int
    note_indices: tuple[int, ...]
    start_time: float
    end_time: float
    # Matched notes / notes expected for the derived extent, so this is
    # directly comparable to SegmentBoundary.confidence_score.
    confidence: float
    # Semitones between the hands when both play the drill in parallel; 0 for a
    # single line. ``start_pitch`` is then the lower hand's.
    hands_apart: int = 0

    @property
    def pattern_key(self) -> tuple[str, int, int, int]:
        """Identity used to resolve a match onto a ReferencePiece row.

        Deliberately excludes ``octaves`` and every cosmetic shape parameter:
        a shorter take of the same drill must resolve onto the existing row
        rather than spawning a per-extent duplicate.
        """
        return (self.family, self.tonic_pc, self.start_pitch, self.hands_apart)

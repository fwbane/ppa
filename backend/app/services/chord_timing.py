"""How together the notes written together were played."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from statistics import fmean, median

from app.schemas.note import NoteEvent

RIGHT_HAND, LEFT_HAND = 1, 2  # MusicXML staff numbers of a piano score

# Three or more notes this far apart, in pitch order, were rolled on purpose.
_ROLL_MIN_NOTES = 3
_ROLL_MIN_SPREAD_MS = 100.0


@dataclass(frozen=True)
class ChordTiming:
    # Onset minus the chord's mean onset, by practice index. Notes played alone
    # and rolled chords are absent: being together does not apply to them.
    offsets: dict[int, float]
    # Right hand minus left hand, one per moment both hands play.
    hand_gaps: list[float]


def measure_chord_timing(
    pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    cluster_by_reference_idx: Mapping[int, int | None],
    *,
    onset_overrides: Mapping[int, float] | None = None,
    staves: Mapping[int, int] | None = None,
    arpeggiated: Collection[int] = (),
) -> ChordTiming:
    overrides, staves = onset_overrides or {}, staves or {}
    chords: dict[int, list[tuple[int, int]]] = {}
    for pair in pairs:
        cluster_id = cluster_by_reference_idx.get(pair[1])
        if cluster_id is not None:
            chords.setdefault(cluster_id, []).append(pair)

    offsets: dict[int, float] = {}
    hand_gaps: list[float] = []
    for chord in chords.values():
        if len(chord) < 2:
            continue
        onset = {pair: overrides.get(pair[0], practice_notes[pair[0]].onset) for pair in chord}
        hands: dict[int | None, list[tuple[int, int]]] = {}
        for pair in chord:
            hands.setdefault(staves.get(pair[1]), []).append(pair)
        if any(ref_idx in arpeggiated for _, ref_idx in chord) or any(
            _rolled([(reference_notes[pair[1]].pitch, onset[pair]) for pair in notes])
            for notes in (chord, *hands.values())
        ):
            continue
        centre = fmean(onset.values())
        for pair in chord:
            offsets[pair[0]] = onset[pair] - centre
        if RIGHT_HAND in hands and LEFT_HAND in hands:
            right, left = (median(onset[pair] for pair in hands[hand]) for hand in (RIGHT_HAND, LEFT_HAND))
            hand_gaps.append(right - left)
    return ChordTiming(offsets=offsets, hand_gaps=hand_gaps)


def _rolled(notes: list[tuple[int, float]]) -> bool:
    onsets = [onset for _, onset in sorted(notes)]
    if len(onsets) < _ROLL_MIN_NOTES or max(onsets) - min(onsets) < _ROLL_MIN_SPREAD_MS:
        return False
    return onsets == sorted(onsets) or onsets == sorted(onsets, reverse=True)

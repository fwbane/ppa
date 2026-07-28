"""Synthetic performances with alignment ground truth known *by construction*.

A reference is a perfect performance of itself: feed a reference in as the
practice and the correct note-to-note pairing is the identity map -- no
annotation needed. Each perturbation below transforms that perfect
performance in a way whose correct alignment is still exactly known, so we
get gold-standard labels for free.

Key invariants every builder upholds:

- ``practice_notes`` is the synthetic performance to feed to the aligner.
- ``expected_pairs`` maps a *practice* index to the *reference* index it was
  derived from -- the one correct pairing. The practice and reference index
  spaces are exactly those the aligner sees (``fine_align(practice_notes,
  reference_notes)``), so downstream metrics compare like-for-like.
- A practice index absent from ``expected_pairs`` is an *inserted* note that
  the aligner is expected to leave unmatched (a spurious/wrong note).
- ``expected_unmatched_ref`` is reference notes the performance never played
  (a dropped passage) -- expected to have no pair.

Builders never reorder or mutate the reference list; they only read it. The
same ``reference_notes`` list must be passed to both the builder and the
aligner so the recorded indices line up.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from app.schemas.note import NoteEvent


@dataclass(frozen=True)
class GroundTruth:
    """A synthetic performance plus its known-correct alignment."""

    label: str
    practice_notes: list[NoteEvent]
    expected_pairs: dict[int, int]
    expected_unmatched_ref: set[int] = field(default_factory=set)
    meta: dict = field(default_factory=dict)


def _clone(
    src: NoteEvent,
    seq: int,
    *,
    onset: float | None = None,
    pitch: int | None = None,
    duration: float | None = None,
    tag: str = "synth",
) -> NoteEvent:
    """Copy a note with a fresh id and optional field overrides."""
    return NoteEvent(
        note_id=f"{tag}-{seq}",
        pitch=src.pitch if pitch is None else pitch,
        onset=src.onset if onset is None else onset,
        duration=src.duration if duration is None else duration,
        velocity=src.velocity,
    )


def _time_bounds(reference_notes: list[NoteEvent]) -> tuple[float, float]:
    onsets = [note.onset for note in reference_notes]
    return min(onsets), max(onsets)


def _fraction_window(reference_notes: list[NoteEvent], start_frac: float, end_frac: float) -> tuple[float, float]:
    t_min, t_max = _time_bounds(reference_notes)
    span = t_max - t_min
    return t_min + start_frac * span, t_min + end_frac * span


def identity(reference_notes: list[NoteEvent]) -> GroundTruth:
    """A flawless performance: every reference note played exactly."""
    practice = [_clone(note, i) for i, note in enumerate(reference_notes)]
    pairs = {i: i for i in range(len(reference_notes))}
    return GroundTruth("identity", practice, pairs)


def tempo_scale(reference_notes: list[NoteEvent], factor: float) -> GroundTruth:
    """Same notes, uniformly faster (factor<1) or slower (factor>1)."""
    if factor <= 0:
        raise ValueError("tempo factor must be positive")
    practice: list[NoteEvent] = []
    pairs: dict[int, int] = {}
    for i, note in enumerate(reference_notes):
        practice.append(_clone(note, i, onset=note.onset * factor, duration=note.duration * factor))
        pairs[i] = i
    return GroundTruth(f"tempo_scale:{factor}", practice, pairs, meta={"factor": factor})


def drop_passage(reference_notes: list[NoteEvent], start_frac: float = 0.4, end_frac: float = 0.6) -> GroundTruth:
    """Skip a contiguous time span -- a missed/omitted passage.

    Onsets of surviving notes are left untouched (a silent gap), so the
    correct alignment is unambiguous: every surviving note pairs with its
    original reference index and the dropped notes have no counterpart.
    """
    t0, t1 = _fraction_window(reference_notes, start_frac, end_frac)
    practice: list[NoteEvent] = []
    pairs: dict[int, int] = {}
    dropped: set[int] = set()
    for i, note in enumerate(reference_notes):
        if t0 <= note.onset <= t1:
            dropped.add(i)
            continue
        pairs[len(practice)] = i
        practice.append(_clone(note, i))
    return GroundTruth(
        "drop_passage",
        practice,
        pairs,
        expected_unmatched_ref=dropped,
        meta={"window_ms": (t0, t1)},
    )


def inject_wrong_notes(reference_notes: list[NoteEvent], count: int = 8, *, seed: int = 0) -> GroundTruth:
    """A clean performance plus ``count`` extra wrong notes.

    Each injected note has no reference counterpart, so the aligner is
    expected to leave every one of them unmatched. They are placed near a
    real onset (so they fall inside the aligner's assignment window and
    genuinely compete) but at a pitch with no reference note there.
    """
    rng = random.Random(seed)
    practice = [_clone(note, i) for i, note in enumerate(reference_notes)]
    pairs = {i: i for i in range(len(reference_notes))}

    positions = sorted(rng.sample(range(len(reference_notes)), min(count, len(reference_notes))))
    for k, pos in enumerate(positions):
        src = reference_notes[pos]
        wrong_pitch = src.pitch + 5 if src.pitch <= 122 else src.pitch - 5
        practice.append(
            NoteEvent(
                note_id=f"synth-wrong-{k}",
                pitch=wrong_pitch,
                onset=src.onset + 25.0,
                duration=src.duration,
                velocity=src.velocity,
            )
        )
        # deliberately NOT added to pairs: expected to stay unmatched.
    return GroundTruth("inject_wrong_notes", practice, pairs, meta={"injected": len(positions)})


def roll_chords(reference_notes: list[NoteEvent], *, spread_ms: float = 120.0, window_ms: float = 30.0) -> GroundTruth:
    """Break every simultaneous chord into a rolled (arpeggiated) chord.

    Notes sharing an onset (within ``window_ms``) are spread out over
    ``spread_ms``. The pairing is unchanged -- each rolled note still
    belongs to its original reference note -- which is exactly the
    rolled-vs-block case ``note_assignment`` is meant to handle.
    """
    order = sorted(range(len(reference_notes)), key=lambda i: (reference_notes[i].onset, reference_notes[i].pitch))
    groups: list[list[int]] = []
    current: list[int] = [order[0]]
    start = reference_notes[order[0]].onset
    for i in order[1:]:
        if reference_notes[i].onset - start <= window_ms:
            current.append(i)
        else:
            groups.append(current)
            current = [i]
            start = reference_notes[i].onset
    groups.append(current)

    practice: list[NoteEvent] = []
    pairs: dict[int, int] = {}
    for group in groups:
        base = min(reference_notes[i].onset for i in group)
        step = spread_ms / len(group)
        for k, i in enumerate(group):
            pairs[len(practice)] = i
            practice.append(_clone(reference_notes[i], i, onset=base + k * step))
    return GroundTruth("roll_chords", practice, pairs, meta={"spread_ms": spread_ms})


def compress_time_range(
    reference_notes: list[NoteEvent],
    *,
    start_frac: float = 0.4,
    end_frac: float = 0.6,
    target_gap_ms: float = 40.0,
) -> GroundTruth:
    """Compress a time span so notes fall close enough to look like one event.

    This reproduces the *input* to the trill/fast-run failure
    (``trill_alignment_investigation.md``): a passage the reference holds as
    a sequence of single notes gets played fast enough that the performance
    grouper (timing-only) may merge it into multi-note "chords". The correct
    alignment is unchanged (identity) -- the same notes are played, only
    faster -- so any reference material dropped *after* this region is a
    genuine alignment failure, not a labelling artifact.

    ``meta`` records the reference indices inside the compressed region and
    those after it, so a metric can measure "was the tail preserved".
    """
    t0, t1 = _fraction_window(reference_notes, start_frac, end_frac)
    order = sorted(range(len(reference_notes)), key=lambda i: reference_notes[i].onset)

    in_region = [i for i in order if t0 <= reference_notes[i].onset <= t1]
    region_indices = set(in_region)
    after_indices = {i for i in order if reference_notes[i].onset > t1}

    new_onset: dict[int, float] = {}
    for k, i in enumerate(in_region):
        new_onset[i] = t0 + k * target_gap_ms
    # Shift the tail earlier by the time the compression saved, so the
    # performance stays continuous instead of leaving an implausible gap.
    original_region_end = max((reference_notes[i].onset for i in in_region), default=t1)
    compressed_region_end = new_onset[in_region[-1]] if in_region else t0
    delta = max(0.0, original_region_end - compressed_region_end)

    practice: list[NoteEvent] = []
    pairs: dict[int, int] = {}
    for i in order:
        onset = reference_notes[i].onset
        if i in region_indices:
            onset = new_onset[i]
        elif i in after_indices:
            onset = onset - delta
        pairs[len(practice)] = i
        practice.append(_clone(reference_notes[i], i, onset=onset))

    return GroundTruth(
        "compress_time_range",
        practice,
        pairs,
        meta={
            "region_ref_indices": region_indices,
            "after_ref_indices": after_indices,
            "window_ms": (t0, t1),
        },
    )

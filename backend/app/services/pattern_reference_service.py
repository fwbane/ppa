"""Materializes recognized interval-pattern drills as ordinary ReferencePiece rows.

Scales and arpeggios used to be 36 hand-authored absolute-pitch MIDI files (12
keys x {scale, arp_lh, arp_rh}), each ingested as its own ReferencePiece. A
scale or arpeggio is fully characterised by a relative interval cycle plus
{tonic, start-octave, extent} (see app.alignment.pattern_catalog), so once a
detector (app.alignment.pattern_matching.detect_patterns) recognizes an
occurrence, this module turns that recognition into an ordinary
ReferencePiece + ReferenceNote rows on demand -- "materializing" it -- so
every downstream consumer (fine alignment, PerformanceAnalyzer, per-note
history, the frontend) keeps treating it exactly like any other ingested
reference and needs no awareness that it was synthesized rather than parsed
from a file.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.alignment.pattern_catalog import FAMILIES_BY_NAME, PatternFamily, PatternMatch
from app.alignment.pattern_matching import synthesize_pattern_notes
from app.db.models import ReferenceNote, ReferencePiece
from app.services.metrics import build_reference_clusters
from app.services.midi_processor import MidiProcessor
from app.services.reference_seed_builder import ReferenceSeedBuilder

# Matches the legacy drill MIDI files' own convention (verified directly
# against A_major_scale_01's and A_major_arp_lh's stored timing_metadata in
# backend.db): ticks_per_beat=480, tempo=750000us/quarter-note (750ms/beat).
# Not arbitrary -- pattern_catalog.GRID_MS (125ms) is exactly a sixth of this
# beat and MAJOR_SCALE.hold_ms (750ms, the apex/final-note hold) is exactly
# one full beat, so this specific tempo is what makes the drill's even
# 125ms-per-note grid land on whole-tick boundaries at all (80 ticks per grid
# step). Reused as-is for freshly materialized rows so a synthesized drill's
# timing_metadata is indistinguishable from what a real ingested MIDI file at
# this same tempo would have produced, and so measure_timing.py's consumers
# get correct measure boundaries without any special-casing for synthesized
# references.
_TICKS_PER_BEAT = 480
_TEMPO_US_PER_QUARTER = 750000
_MS_PER_TICK = (_TEMPO_US_PER_QUARTER / 1000) / _TICKS_PER_BEAT
_TIME_SIGNATURE = {"tick": 0, "numerator": 4, "denominator": 4}

# Top key of an 88-key keyboard (C8). A pattern detected starting unusually
# high on the keyboard could otherwise materialize a reference whose apex is
# above the instrument's range.
_MAX_PIANO_PITCH = 108

_PITCH_CLASS_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")


def _pitch_name(pitch: int) -> str:
    """Scientific pitch notation (MIDI 60 = C4), used only to disambiguate a title."""
    return f"{_PITCH_CLASS_NAMES[pitch % 12]}{pitch // 12 - 1}"


def pattern_params_for(
    match: PatternMatch,
    *,
    octaves: int,
    repeat_apex: bool,
    tail_trim: int,
) -> dict:
    """Single place the on-disk pattern_params shape gets assembled.

    ``octaves`` is deliberately a caller-supplied parameter rather than
    ``match.octaves``: when called from a fresh materialization it is the
    family's (possibly keyboard-clamped) canonical extent, not merely wide
    enough for the one match that triggered creation, so that a shorter future
    take of the same drill still resolves onto this same row instead of
    spawning another one (see resolve_pattern_reference).
    """
    return {
        "tonic_pc": match.tonic_pc,
        "start_pitch": match.start_pitch,
        "octaves": octaves,
        "repeat_apex": repeat_apex,
        "tail_trim": tail_trim,
    }


def _clamped_octaves(family: PatternFamily, start_pitch: int) -> int:
    """Shrink canonical_octaves so the apex never exceeds the top piano key.

    apex_pitch == start_pitch + octaves*12 exactly for every family in the
    catalog today, since each family's ascending_cycle sums to 12 semitones by
    construction. Floored at 1 octave rather than letting a pathologically
    high start_pitch collapse to a zero-length (or negative) drill: a
    single-octave-or-more shape that slightly overshoots the nominal 108
    ceiling is still a meaningful materialized reference, whereas a
    zero-octave one is not a scale/arpeggio at all (pattern_pitches degenerates
    to one repeated note). In practice this floor only bites for a
    start_pitch above 96 (i.e. within one octave of the ceiling already), and
    a real 88-key-piano performance cannot produce a genuine pattern match
    starting that high with a full octave to ascend through in the first
    place -- the detector's own min_run_notes requirement forecloses it.
    """
    max_octaves = (_MAX_PIANO_PITCH - start_pitch) // 12
    return max(1, min(family.canonical_octaves, max_octaves))


def _canonical_pattern_key_string(family: str, tonic_pc: int, start_pitch: int) -> str:
    """Deterministic identity string hashed into file_sha256 for a materialized row.

    Built from pattern_key's own fields (family, tonic_pc, start_pitch) --
    deliberately not octaves/repeat_apex/tail_trim, which are shape details,
    not identity -- so resolving the same drill twice, even via two racing
    requests, hashes to the same file_sha256 and collides on the table's
    existing UNIQUE constraint instead of silently duplicating.
    """
    return f"pattern:{family}:{tonic_pc}:{start_pitch}"


def _build_timing_metadata(total_duration_ms: float) -> dict:
    """Synthesize a timing_metadata dict shaped like MidiProcessor's real output.

    Reuses MidiProcessor._build_measure_starts_ms directly (bypassing MIDI
    parsing entirely) the same way scripts/backfill_reference_timing_metadata.py
    already does for the legacy drills that lack an explicit time_signature
    event -- there is no MIDI file backing a materialized reference, but the
    measure math only needs ticks_per_beat/total_ticks/time_signatures/
    tempo_changes, all of which are fully determined by the fixed tempo above
    and this reference's own total duration.
    """
    total_ticks = round(total_duration_ms / _MS_PER_TICK)
    tempo_changes = [{"tick": 0, "tempo": _TEMPO_US_PER_QUARTER, "time_ms": 0.0}]
    measure_starts_ms = MidiProcessor("")._build_measure_starts_ms(
        ticks_per_beat=_TICKS_PER_BEAT,
        total_ticks=total_ticks,
        time_signatures=[dict(_TIME_SIGNATURE)],
        tempo_changes=tempo_changes,
    )
    return {
        "ticks_per_beat": _TICKS_PER_BEAT,
        "tempo_changes": tempo_changes,
        "time_signatures": [dict(_TIME_SIGNATURE)],
        "measure_starts_ms": measure_starts_ms,
        "total_ticks": int(total_ticks),
        "total_duration_ms": round(total_duration_ms, 6),
    }


def resolve_pattern_reference(db: Session, match: PatternMatch) -> ReferencePiece:
    """Find or create the ReferencePiece a recognized drill occurrence should score against.

    Reuse comes first and is intentionally lenient on extent: a 4-octave
    A-major run must land on the existing 6-octave A_major_scale_01 row rather
    than spawning a per-extent duplicate, so the query below picks the
    SMALLEST row whose stored extent still covers what was actually played.
    The unplayed remainder is exactly the partial-play case glocal_align/
    fine_align already handle for free -- a bad patch or a genuinely unplayed
    remainder shows up as bounded gap cost against the forced-full-span query,
    not as a shorter match, and quality is judged only on the chords that
    actually got a real correspondence (see dtw_aligner.fine_align's comment
    on match_query_length) -- so nothing downstream needs special-casing for a
    shorter take of the same drill.
    """
    family = FAMILIES_BY_NAME[match.family]

    existing = db.scalars(
        select(ReferencePiece)
        .where(
            ReferencePiece.pattern_family == match.family,
            ReferencePiece.pattern_params["tonic_pc"].as_integer() == match.tonic_pc,
            ReferencePiece.pattern_params["start_pitch"].as_integer() == match.start_pitch,
            ReferencePiece.pattern_params["octaves"].as_integer() >= match.octaves,
        )
        .order_by(ReferencePiece.pattern_params["octaves"].as_integer().asc())
    ).first()
    if existing is not None:
        return existing

    octaves = _clamped_octaves(family, match.start_pitch)
    repeat_apex = family.repeat_apex
    # Fresh drills always close on the root (tail_trim=0), unlike the 24
    # legacy hand-authored arp files, which stop one note short of returning
    # to the root and get backfilled with tail_trim=1 to reproduce that exact
    # quirk byte-for-byte (see scripts/backfill_reference_pattern_params.py).
    # That inconsistency between old and new rows is intentional and
    # harmless: tail_trim is deliberately not part of pattern_key/identity, so
    # it can never affect which row a match resolves onto, only the shape of
    # a row materialized from scratch.
    tail_trim = 0

    notes = synthesize_pattern_notes(
        family,
        match.start_pitch,
        octaves,
        repeat_apex=repeat_apex,
        tail_trim=tail_trim,
    )
    params = pattern_params_for(match, octaves=octaves, repeat_apex=repeat_apex, tail_trim=tail_trim)
    key_string = _canonical_pattern_key_string(match.family, match.tonic_pc, match.start_pitch)
    file_sha256 = hashlib.sha256(key_string.encode("utf-8")).hexdigest()
    total_duration_ms = notes[-1].onset + notes[-1].duration

    reference = ReferencePiece(
        title=f"{family.display_name(match.tonic_pc)} (from {_pitch_name(match.start_pitch)})",
        composer="Exercise",
        filename=None,
        file_sha256=file_sha256,
        coarse_seed_signature=ReferenceSeedBuilder().build_seed_signature(notes),
        timing_metadata=_build_timing_metadata(total_duration_ms),
        seed_version=1,
        pattern_family=match.family,
        pattern_params=params,
    )
    db.add(reference)
    try:
        db.flush()
    except IntegrityError:
        # Same drill resolved twice concurrently (or a previous resolve
        # committed between our lookup query and this insert): file_sha256's
        # UNIQUE constraint is the actual idempotency guarantee here, the
        # lookup above is just the fast/common path. Discard our attempted
        # insert and return whichever row actually won.
        db.rollback()
        return db.scalars(select(ReferencePiece).where(ReferencePiece.file_sha256 == file_sha256)).one()

    cluster_by_index = build_reference_clusters(notes)
    for idx, note in enumerate(notes):
        db.add(
            ReferenceNote(
                reference_id=reference.id,
                note_index=idx,
                pitch=note.pitch,
                onset=note.onset,
                duration=note.duration,
                velocity=note.velocity,
                cluster_id=cluster_by_index.get(idx),
            )
        )

    db.commit()
    db.refresh(reference)
    return reference

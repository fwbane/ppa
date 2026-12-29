"""Import MusicXML scores as reference notes.

A score reference differs from a MIDI reference in three ways:

- Ornaments are *signs on a note*, not a list of attacks. Notation software
  often also stores one editor's written-out realization as hidden cue notes
  (for playback); those are dropped, because matching a performance against
  somebody else's realization is exactly what makes trills misalign.
- Tied notes are one note, and two voices sharing a key at the same moment are
  one key strike, so neither yields a phantom "missed" note.
- Every note has a position in beats, and bar lines are known, not inferred.

Onsets in milliseconds are nominal (constant tempo): downstream metrics fit a
local tempo ratio, so only the proportions matter. Repeats are not unfolded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import io
from pathlib import Path
import tempfile
import warnings
import xml.etree.ElementTree as ET
import zipfile

from app.schemas.note import NoteEvent

SCORE_SUFFIXES = frozenset({".musicxml", ".xml", ".mxl"})
NOMINAL_QUARTER_MS = 500.0

# MusicXML names. "inverted-mordent" is the short upper-neighbour trill sign.
_ORNAMENT_TAGS = frozenset(
    {
        "trill-mark",
        "mordent",
        "inverted-mordent",
        "turn",
        "inverted-turn",
        "delayed-turn",
        "delayed-inverted-turn",
        "shake",
        "schleifer",
        "tremolo",
    }
)


class ScoreImportError(Exception):
    """The file is not a score this importer can read."""


@dataclass(frozen=True)
class ScoreNoteInfo:
    """Score-only facts about one note, parallel to ``ImportedScore.notes``."""

    onset_beat: float  # quarter notes from the start of the score
    duration_beat: float
    voice: int
    staff: int | None = None  # 1 = right hand, 2 = left
    ornament: str | None = None
    arpeggiated: bool = False


@dataclass(frozen=True)
class ImportedScore:
    notes: list[NoteEvent]
    info: list[ScoreNoteInfo]
    measure_starts_ms: list[float]
    hidden_notes_dropped: int = 0
    grace_notes_dropped: int = 0
    unisons_merged: int = 0
    warnings: list[str] = field(default_factory=list)


def is_score_filename(filename: str) -> bool:
    return Path(filename).suffix.lower() in SCORE_SUFFIXES


def import_score(content: bytes) -> ImportedScore:
    """Parse MusicXML (plain or compressed .mxl) into reference notes."""
    import partitura  # heavy import; only needed when a score is ingested

    try:
        root = ET.fromstring(_uncompressed(content))
    except (ET.ParseError, zipfile.BadZipFile, KeyError) as exc:
        raise ScoreImportError(f"Not readable as MusicXML: {exc}") from exc
    if root.tag != "score-partwise":
        raise ScoreImportError(f"Unsupported MusicXML root element '{root.tag}'.")

    hidden_dropped = _drop_unplayed_notes(root)
    signs = _tag_notes(root)
    staves = _note_staves(root)
    has_repeats = root.find(".//repeat") is not None

    try:
        with tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
            warnings.simplefilter("ignore")
            path = Path(folder) / "score.musicxml"
            ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
            score = partitura.load_musicxml(str(path))
            part = partitura.score.merge_parts(score.parts)
            rows = part.note_array(include_grace_notes=True)
            bar_quarters = [float(part.quarter_map(bar.start.t)) for bar in part.iter_all(partitura.score.Measure)]
    except Exception as exc:  # partitura raises many unrelated types on bad input
        raise ScoreImportError(f"Could not interpret the score: {exc}") from exc

    # Same key, same moment, two voices: one key strike, held for the longer.
    strikes: dict[tuple[float, int], dict] = {}
    grace_dropped = 0
    played = 0
    for row in rows:
        if row["is_grace"]:
            grace_dropped += 1
            continue
        played += 1
        ornament, arpeggiated = signs.get(str(row["id"]), (None, False))
        key = (round(float(row["onset_quarter"]), 6), int(row["pitch"]))
        strike = strikes.setdefault(
            key, {"duration": 0.0, "voice": int(row["voice"]), "staff": staves.get(str(row["id"])), "ornament": None, "arpeggiated": False}
        )
        strike["duration"] = max(strike["duration"], float(row["duration_quarter"]))
        strike["ornament"] = strike["ornament"] or ornament
        strike["arpeggiated"] = strike["arpeggiated"] or arpeggiated
    if not strikes:
        raise ScoreImportError("No playable notes found.")

    # Pickup bars have negative positions; start the score at zero.
    origin = min([key[0] for key in strikes] + bar_quarters)
    notes: list[NoteEvent] = []
    info: list[ScoreNoteInfo] = []
    for index, ((quarter, pitch), strike) in enumerate(sorted(strikes.items()), start=1):
        beat = quarter - origin
        notes.append(
            NoteEvent(
                note_id=f"note-{index}",
                pitch=pitch,
                onset=round(beat * NOMINAL_QUARTER_MS, 3),
                duration=round(max(strike["duration"] * NOMINAL_QUARTER_MS, 1.0), 3),
                velocity=64,
            )
        )
        info.append(
            ScoreNoteInfo(
                onset_beat=round(beat, 6),
                duration_beat=round(strike["duration"], 6),
                voice=strike["voice"],
                staff=strike["staff"],
                ornament=strike["ornament"],
                arpeggiated=strike["arpeggiated"],
            )
        )

    notices = ["Repeats are not unfolded; the score is read once through."] if has_repeats else []
    return ImportedScore(
        notes=notes,
        info=info,
        measure_starts_ms=sorted({round((q - origin) * NOMINAL_QUARTER_MS, 3) for q in bar_quarters}),
        hidden_notes_dropped=hidden_dropped,
        grace_notes_dropped=grace_dropped,
        unisons_merged=played - len(strikes),
        warnings=notices,
    )


def _uncompressed(content: bytes) -> bytes:
    if not content.startswith(b"PK"):
        return content
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        container = ET.fromstring(archive.read("META-INF/container.xml"))
        for element in container.iter():
            if element.tag.endswith("rootfile") and "full-path" in element.attrib:
                return archive.read(element.attrib["full-path"])
    raise KeyError("no rootfile in the .mxl container")


def _drop_unplayed_notes(root: ET.Element) -> int:
    """Remove hidden and cue notes in place, keeping every other note's timing."""
    dropped = 0
    for measure in root.iter("measure"):
        children = list(measure)
        rebuilt: list[ET.Element] = []
        head_dropped = False  # the current chord's first note was removed
        for child in children:
            if child.tag != "note" or child.find("rest") is not None:
                rebuilt.append(child)
                head_dropped = False
                continue
            chord_tag = child.find("chord")
            in_chord = chord_tag is not None
            unplayed = child.get("print-object") == "no" or child.find("cue") is not None
            if unplayed:
                dropped += 1
                if not in_chord:
                    head_dropped = True
                    duration = child.findtext("duration")
                    if duration:  # grace notes have none and take no time
                        forward = ET.Element("forward")
                        ET.SubElement(forward, "duration").text = duration
                        rebuilt.append(forward)
                continue
            if in_chord and head_dropped:
                # This note inherits the head's role; it now advances time.
                child.remove(chord_tag)
                if rebuilt and rebuilt[-1].tag == "forward":
                    rebuilt.pop()
            head_dropped = False
            rebuilt.append(child)
        for child in children:
            measure.remove(child)
        measure.extend(rebuilt)
    return dropped


def _tag_notes(root: ET.Element) -> dict[str, tuple[str | None, bool]]:
    """Give every note a unique id and collect its signs by that id.

    MusicXML ids are optional and usually absent; without them partitura gives
    all notes the same id, which silently breaks anything keyed on it.
    """
    signs: dict[str, tuple[str | None, bool]] = {}
    for index, note in enumerate(root.iter("note")):
        note_id = f"s{index}"
        note.set("id", note_id)
        ornament = next(
            (sign.tag for group in note.iter("ornaments") for sign in group if sign.tag in _ORNAMENT_TAGS), None
        )
        arpeggiated = note.find(".//arpeggiate") is not None
        if ornament or arpeggiated:
            signs[note_id] = (ornament, arpeggiated)
    return signs


def _note_staves(root: ET.Element) -> dict[str, int]:
    """Piano staff (1 = right hand, 2 = left) by the ids ``_tag_notes`` gave.

    Usually one part with two staves; some files store each hand as a part of
    its own. Any other layout says nothing about hands, so it yields nothing.
    """
    parts = root.findall("part")
    if len(parts) == 2:
        return {note.get("id", ""): hand for hand, part in enumerate(parts, start=1) for note in part.iter("note")}
    staves = {note.get("id", ""): int(note.findtext("staff") or 1) for note in root.iter("note")}
    return staves if len(parts) == 1 and set(staves.values()) == {1, 2} else {}

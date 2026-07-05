from __future__ import annotations

from pathlib import Path

import mido
import pytest

from app.services.midi_processor import MidiProcessingError, MidiProcessor


def _write_midi(path: Path, messages: list[mido.Message | mido.MetaMessage], ticks_per_beat: int = 480) -> None:
    midi = mido.MidiFile(ticks_per_beat=ticks_per_beat)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    track.extend(messages)
    midi.save(path)


def test_extract_notes_single_note_sequence(tmp_path):
    midi_path = tmp_path / "single.mid"
    _write_midi(
        midi_path,
        [
            mido.Message("note_on", note=60, velocity=100, time=0),
            mido.Message("note_off", note=60, velocity=0, time=480),
            mido.Message("note_on", note=62, velocity=90, time=0),
            mido.Message("note_off", note=62, velocity=0, time=480),
        ],
    )

    notes = MidiProcessor(str(midi_path)).extract_notes()
    assert len(notes) == 2
    assert notes[0].pitch == 60
    assert notes[0].onset == 0.0
    assert notes[0].duration == 500.0
    assert notes[1].pitch == 62
    assert notes[1].onset == 500.0
    assert notes[1].duration == 500.0


def test_extract_notes_chord_is_deterministically_ordered(tmp_path):
    midi_path = tmp_path / "chord.mid"
    _write_midi(
        midi_path,
        [
            mido.Message("note_on", note=64, velocity=80, time=0),
            mido.Message("note_on", note=60, velocity=90, time=0),
            mido.Message("note_off", note=64, velocity=0, time=480),
            mido.Message("note_off", note=60, velocity=0, time=0),
        ],
    )

    notes = MidiProcessor(str(midi_path)).extract_notes()
    assert [note.pitch for note in notes] == [60, 64]
    assert all(note.onset == 0.0 for note in notes)


def test_extract_notes_respects_tempo_changes(tmp_path):
    midi_path = tmp_path / "tempo.mid"
    _write_midi(
        midi_path,
        [
            mido.Message("note_on", note=60, velocity=100, time=0),
            mido.Message("note_off", note=60, velocity=0, time=480),
            mido.MetaMessage("set_tempo", tempo=1000000, time=0),
            mido.Message("note_on", note=62, velocity=100, time=0),
            mido.Message("note_off", note=62, velocity=0, time=480),
        ],
    )

    notes = MidiProcessor(str(midi_path)).extract_notes()
    assert len(notes) == 2
    assert notes[0].duration == 500.0
    assert notes[1].onset == 500.0
    assert notes[1].duration == 1000.0


def test_extract_notes_rejects_malformed_midi(tmp_path):
    midi_path = tmp_path / "broken.mid"
    midi_path.write_bytes(b"not a real midi file")

    with pytest.raises(MidiProcessingError):
        MidiProcessor(str(midi_path)).extract_notes()


def test_generate_piano_roll_data_shape(tmp_path):
    midi_path = tmp_path / "roll.mid"
    _write_midi(
        midi_path,
        [
            mido.Message("note_on", note=60, velocity=100, time=0),
            mido.Message("note_off", note=60, velocity=0, time=480),
        ],
    )

    processor = MidiProcessor(str(midi_path))
    notes = processor.extract_notes()
    payload = processor.generate_piano_roll_data(notes)
    assert payload["note_count"] == 1
    assert payload["start_time"] == 0.0
    assert payload["end_time"] == 500.0
    assert payload["notes"][0]["pitch"] == 60


def test_extract_notes_with_metadata_includes_timing_map(tmp_path):
    midi_path = tmp_path / "timed.mid"
    _write_midi(
        midi_path,
        [
            mido.MetaMessage("time_signature", numerator=3, denominator=4, time=0),
            mido.Message("note_on", note=60, velocity=100, time=0),
            mido.Message("note_off", note=60, velocity=0, time=480),
            mido.MetaMessage("set_tempo", tempo=600000, time=0),
            mido.Message("note_on", note=62, velocity=90, time=0),
            mido.Message("note_off", note=62, velocity=0, time=480),
        ],
    )

    notes, metadata = MidiProcessor(str(midi_path)).extract_notes_with_metadata()
    assert len(notes) == 2
    assert metadata.timing_metadata is not None
    assert metadata.timing_metadata["ticks_per_beat"] == 480
    assert metadata.timing_metadata["tempo_changes"][0]["tick"] == 0
    assert metadata.timing_metadata["time_signatures"][0]["numerator"] == 3
    assert metadata.timing_metadata["measure_starts_ms"][0] == 0.0

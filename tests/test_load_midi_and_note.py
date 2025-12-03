import types

from src.load_midi import load_midi_notes, create_pitch_vector
from src.note import Note


class DummyPMNote:
    def __init__(self, pitch: int, start: float, end: float, velocity: int) -> None:
        self.pitch = pitch
        self.start = start
        self.end = end
        self.velocity = velocity


class DummyInstrument:
    def __init__(self, notes):
        self.notes = notes
        self.is_drum = False


def make_dummy_midi(notes):
    midi = types.SimpleNamespace()
    midi.instruments = [DummyInstrument(notes)]
    return midi


def test_load_midi_notes_uses_common_io_load_midi(monkeypatch):
    from src import load_midi as load_midi_module

    dummy_notes = [
        DummyPMNote(60, 0.0, 0.5, 100),
        DummyPMNote(62, 0.5, 1.0, 90),
    ]
    dummy_midi = make_dummy_midi(dummy_notes)

    def fake_load_midi(path: str):
        # Assert the function is called with the path we pass into load_midi_notes
        assert path == "fake.mid"
        return dummy_midi

    monkeypatch.setattr(load_midi_module, "load_midi", fake_load_midi)

    notes = load_midi_notes("fake.mid")

    assert len(notes) == 2
    assert isinstance(notes[0], Note)
    assert notes[0].pitch == 60
    assert notes[1].start_time == 0.5
    # Ensure notes are sorted by start_time
    assert notes[0].start_time <= notes[1].start_time


def test_create_pitch_vector_empty_returns_empty_string():
    assert create_pitch_vector([]) == ""


def test_create_pitch_vector_with_notes():
    notes = [
        Note(pitch=60, start_time=0.0, end_time=0.5, velocity=100),
        Note(pitch=62, start_time=0.5, end_time=1.0, velocity=90),
        Note(pitch=64, start_time=1.0, end_time=1.5, velocity=80),
    ]

    vector = create_pitch_vector(notes)

    assert vector == "60,62,64"


def test_note_duration_property():
    note = Note(pitch=60, start_time=1.0, end_time=1.25, velocity=100)
    assert note.duration == 0.25



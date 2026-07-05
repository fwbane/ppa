"""MIDI parsing and normalization utilities."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import mido
from mido.midifiles.meta import KeySignatureError

from app.schemas.note import NoteEvent


class MidiProcessingError(Exception):
    """Raised when MIDI content is invalid or cannot be parsed."""

    def __init__(self, message: str, code: str = "invalid_midi", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code

    def to_response(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message}


@dataclass(frozen=True)
class MidiParseMetadata:
    """Summary metadata produced while parsing MIDI files."""

    file_path: str
    ticks_per_beat: int
    note_count: int
    total_duration_ms: float
    timing_metadata: dict[str, object] | None = None


class MidiProcessor:
    """Parses MIDI files into deterministic, normalized note events."""

    def __init__(self, file_path: str):
        self.file_path = file_path

    def _load_midi(self) -> mido.MidiFile:
        try:
            return mido.MidiFile(self.file_path)
        except (OSError, EOFError, ValueError, KeyError, TypeError, KeySignatureError) as exc:
            raise MidiProcessingError("Unable to parse MIDI file. File may be corrupt or unsupported.") from exc

    def _extract_notes_from_midi(self, midi: mido.MidiFile) -> list[NoteEvent]:
        merged_track = mido.merge_tracks(midi.tracks)

        current_tempo = 500000
        current_seconds = 0.0
        active_notes: dict[tuple[int, int], list[tuple[float, int]]] = {}
        raw_notes: list[tuple[float, int, float, int]] = []

        for msg in merged_track:
            delta_seconds = mido.tick2second(msg.time, midi.ticks_per_beat, current_tempo)
            current_seconds += delta_seconds

            if msg.type == "set_tempo":
                current_tempo = msg.tempo
                continue

            if not hasattr(msg, "note"):
                continue

            channel = getattr(msg, "channel", 0)
            key = (channel, msg.note)

            if msg.type == "note_on" and msg.velocity > 0:
                active_notes.setdefault(key, []).append((current_seconds, msg.velocity))
                continue

            if msg.type in {"note_off", "note_on"}:
                if key not in active_notes or not active_notes[key]:
                    continue
                start_seconds, velocity = active_notes[key].pop()
                duration_ms = max(0.0, (current_seconds - start_seconds) * 1000.0)
                if duration_ms == 0.0:
                    continue
                raw_notes.append(
                    (
                        start_seconds * 1000.0,
                        msg.note,
                        duration_ms,
                        velocity,
                    )
                )

        raw_notes.sort(key=lambda n: (n[0], n[1], n[2], n[3]))
        notes: list[NoteEvent] = []
        for idx, (onset_ms, pitch, duration_ms, velocity) in enumerate(raw_notes, start=1):
            notes.append(
                NoteEvent(
                    note_id=f"note-{idx}",
                    pitch=pitch,
                    onset=round(onset_ms, 3),
                    duration=round(duration_ms, 3),
                    velocity=velocity,
                )
            )
        return notes

    def _collect_tempo_segments(self, midi: mido.MidiFile) -> tuple[list[dict[str, float | int]], int]:
        merged_track = mido.merge_tracks(midi.tracks)
        absolute_tick = 0
        tempos: list[tuple[int, int]] = [(0, 500000)]
        seen_tick0_tempo = False
        for msg in merged_track:
            absolute_tick += msg.time
            if msg.type != "set_tempo":
                continue
            if absolute_tick == 0:
                seen_tick0_tempo = True
                tempos[0] = (0, int(msg.tempo))
                continue
            tempos.append((absolute_tick, int(msg.tempo)))

        if not seen_tick0_tempo and tempos[0][1] != 500000:
            tempos.insert(0, (0, 500000))

        tempos.sort(key=lambda item: item[0])
        deduped: list[tuple[int, int]] = []
        for tick, tempo in tempos:
            if deduped and deduped[-1][0] == tick:
                deduped[-1] = (tick, tempo)
                continue
            deduped.append((tick, tempo))

        tempo_changes: list[dict[str, float | int]] = []
        current_ms = 0.0
        for idx, (tick, tempo) in enumerate(deduped):
            tempo_changes.append(
                {
                    "tick": int(tick),
                    "tempo": int(tempo),
                    "time_ms": round(current_ms, 6),
                }
            )
            if idx + 1 >= len(deduped):
                continue
            next_tick = deduped[idx + 1][0]
            delta_seconds = mido.tick2second(next_tick - tick, midi.ticks_per_beat, tempo)
            current_ms += delta_seconds * 1000.0
        return tempo_changes, absolute_tick

    def _collect_time_signatures(self, midi: mido.MidiFile) -> list[dict[str, int]]:
        merged_track = mido.merge_tracks(midi.tracks)
        absolute_tick = 0
        signatures: list[dict[str, int]] = []
        for msg in merged_track:
            absolute_tick += msg.time
            if msg.type != "time_signature":
                continue
            signatures.append(
                {
                    "tick": int(absolute_tick),
                    "numerator": int(msg.numerator),
                    "denominator": int(msg.denominator),
                }
            )
        signatures.sort(key=lambda event: event["tick"])
        deduped: list[dict[str, int]] = []
        for event in signatures:
            if deduped and deduped[-1]["tick"] == event["tick"]:
                deduped[-1] = event
                continue
            deduped.append(event)
        return deduped

    def _tick_to_ms(self, tick: int, tempo_changes: list[dict[str, float | int]], ticks_per_beat: int) -> float:
        if tick <= 0 or not tempo_changes:
            return 0.0
        total_ms = 0.0
        for idx, event in enumerate(tempo_changes):
            start_tick = int(event["tick"])
            tempo = int(event["tempo"])
            if tick <= start_tick:
                break
            if idx + 1 < len(tempo_changes):
                end_tick = min(tick, int(tempo_changes[idx + 1]["tick"]))
            else:
                end_tick = tick
            if end_tick <= start_tick:
                continue
            total_ms += mido.tick2second(end_tick - start_tick, ticks_per_beat, tempo) * 1000.0
            if end_tick == tick:
                break
        return total_ms

    def _measure_length_ticks(self, numerator: int, denominator: int, ticks_per_beat: int) -> int:
        beat_scale = 4.0 / max(float(denominator), 1.0)
        return max(int(round(numerator * beat_scale * ticks_per_beat)), 1)

    def _build_measure_starts_ms(
        self,
        *,
        ticks_per_beat: int,
        total_ticks: int,
        time_signatures: list[dict[str, int]],
        tempo_changes: list[dict[str, float | int]],
    ) -> list[float]:
        if total_ticks <= 0:
            return [0.0]
        if not time_signatures:
            return []

        signatures = sorted(time_signatures, key=lambda event: event["tick"])
        if signatures[0]["tick"] > 0:
            signatures.insert(0, {"tick": 0, "numerator": 4, "denominator": 4})

        starts: list[float] = [0.0]
        for idx, sig in enumerate(signatures):
            segment_start_tick = int(sig["tick"])
            segment_end_tick = (
                int(signatures[idx + 1]["tick"]) if idx + 1 < len(signatures) else int(total_ticks)
            )
            if segment_end_tick <= segment_start_tick:
                continue
            measure_ticks = self._measure_length_ticks(sig["numerator"], sig["denominator"], ticks_per_beat)
            cursor = segment_start_tick
            while cursor < segment_end_tick:
                if cursor > 0:
                    starts.append(round(self._tick_to_ms(cursor, tempo_changes, ticks_per_beat), 6))
                cursor += measure_ticks
        deduped = sorted({round(start, 6) for start in starts})
        return deduped

    def _extract_timing_metadata(self, midi: mido.MidiFile, total_duration_ms: float) -> dict[str, object]:
        tempo_changes, total_ticks = self._collect_tempo_segments(midi)
        time_signatures = self._collect_time_signatures(midi)
        measure_starts_ms = self._build_measure_starts_ms(
            ticks_per_beat=midi.ticks_per_beat,
            total_ticks=total_ticks,
            time_signatures=time_signatures,
            tempo_changes=tempo_changes,
        )
        return {
            "ticks_per_beat": midi.ticks_per_beat,
            "tempo_changes": tempo_changes,
            "time_signatures": time_signatures,
            "measure_starts_ms": measure_starts_ms,
            "total_ticks": int(total_ticks),
            "total_duration_ms": round(total_duration_ms, 6),
        }

    def extract_notes(self) -> list[NoteEvent]:
        midi = self._load_midi()
        return self._extract_notes_from_midi(midi)

    def generate_piano_roll_data(self, notes: list[NoteEvent]) -> dict:
        if not notes:
            return {"note_count": 0, "start_time": 0.0, "end_time": 0.0, "notes": []}

        start_time = min(note.onset for note in notes)
        end_time = max(note.onset + note.duration for note in notes)
        return {
            "note_count": len(notes),
            "start_time": round(start_time, 3),
            "end_time": round(end_time, 3),
            "notes": [note.model_dump() for note in notes],
        }

    def extract_notes_with_metadata(self) -> tuple[list[NoteEvent], MidiParseMetadata]:
        midi = self._load_midi()
        notes = self._extract_notes_from_midi(midi)
        duration_ms = max((note.onset + note.duration for note in notes), default=0.0)
        timing_metadata = self._extract_timing_metadata(midi, total_duration_ms=duration_ms)
        metadata = MidiParseMetadata(
            file_path=str(Path(self.file_path)),
            ticks_per_beat=midi.ticks_per_beat,
            note_count=len(notes),
            total_duration_ms=round(duration_ms, 3),
            timing_metadata=timing_metadata,
        )
        return notes, metadata

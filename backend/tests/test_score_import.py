from __future__ import annotations

import io
import zipfile

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.alignment.ornament_matching import match_ornaments
from app.db.models import Base, PerformanceNote, PracticeSession, ReferenceNote, ReferencePiece, Segment
from app.schemas.note import NoteEvent
from app.services.practice_ingestion_service import analyze_practice
from app.services.reference_ingestion_service import ReferenceIngestionService
from app.services.score_import import ScoreImportError, import_score


def _note(step, octave, duration, *, extra="", attrs="", voice=1):
    chord = "<chord/>" if "<chord/>" in extra else ""
    cue = "<cue/>" if "<cue/>" in extra else ""
    tie = "".join(t for t in ('<tie type="start"/>', '<tie type="stop"/>') if t in extra)
    notations = extra.split("|", 1)[1] if "|" in extra else ""
    return (
        f"<note {attrs}>{cue}{chord}<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
        f"<duration>{duration}</duration>{tie}<voice>{voice}</voice><type>quarter</type>{notations}</note>"
    )


HIDDEN = 'print-object="no"'
TRILL = "|<notations><ornaments><trill-mark/></ornaments></notations>"
ROLL = "|<notations><arpeggiate/></notations>"


def _score(*measures: str) -> bytes:
    """4/4 score with 8 divisions per quarter."""
    head = "<attributes><divisions>8</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
    bars = "".join(
        f'<measure number="{i}">{head if i == 1 else ""}{body}</measure>' for i, body in enumerate(measures, start=1)
    )
    return (
        '<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>P</part-name></score-part>'
        f'</part-list><part id="P1">{bars}</part></score-partwise>'
    ).encode()


def _summary(score):
    return [(n.pitch, i.onset_beat, i.duration_beat) for n, i in zip(score.notes, score.info)]


def test_hidden_trill_realization_is_dropped_and_sign_kept():
    # Trilled half note, then the hidden realization in voice 2, then C5.
    realization = "".join(_note(s, 4, 4, extra="<cue/>", attrs=HIDDEN, voice=2) for s in "ABAB")
    score = import_score(
        _score(_note("A", 4, 16, extra=TRILL) + "<backup><duration>16</duration></backup>" + realization + _note("C", 5, 16))
    )
    assert _summary(score) == [(69, 0.0, 2.0), (72, 2.0, 2.0)]
    assert [i.ornament for i in score.info] == ["trill-mark", None]
    assert score.hidden_notes_dropped == 4


def test_visible_chord_member_keeps_its_place_when_chord_head_is_hidden():
    score = import_score(
        _score(_note("C", 4, 8, attrs=HIDDEN) + _note("E", 4, 8, extra="<chord/>") + _note("G", 4, 8))
    )
    assert _summary(score) == [(64, 0.0, 1.0), (67, 1.0, 1.0)]


def test_ties_and_unisons_are_single_notes():
    tied = _note("C", 4, 32, extra='<tie type="start"/>') + "<backup><duration>32</duration></backup>"
    score = import_score(
        _score(tied + _note("C", 4, 8, voice=2), _note("C", 4, 8, extra='<tie type="stop"/>') + _note("D", 4, 24))
    )
    assert _summary(score) == [(60, 0.0, 5.0), (62, 5.0, 3.0)]
    assert score.unisons_merged == 1
    assert score.measure_starts_ms == [0.0, 2000.0]


def test_arpeggio_mark_and_compressed_file():
    content = _score(_note("C", 4, 32, extra=ROLL) + _note("E", 4, 32, extra="<chord/>" + ROLL))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="s.xml"/></rootfiles></container>')
        archive.writestr("s.xml", content)
    score = import_score(buffer.getvalue())
    assert [i.arpeggiated for i in score.info] == [True, True]


@pytest.mark.parametrize("content", [b"not xml", b"PK broken", b"<score-timewise/>", _score("")])
def test_unreadable_scores_raise_import_error(content):
    with pytest.raises(ScoreImportError):
        import_score(content)


def _events(items):
    return [NoteEvent(note_id=str(i), pitch=p, onset=o, duration=100.0, velocity=64) for i, (p, o) in enumerate(items)]


def test_ornament_absorbs_neighbours_only_inside_its_span():
    reference = _events([(60, 0), (69, 1000), (60, 2000), (60, 3000)])
    reference[1] = reference[1].model_copy(update={"duration": 1000.0})
    played = _events(
        [(60, 0), (71, 990), (69, 1100), (71, 1200), (69, 1300), (75, 1400), (60, 2000), (71, 2600), (60, 3000)]
    )
    pairs = [(0, 0), (2, 1), (6, 2), (8, 3)]
    # 75 is no neighbour (a real wrong note); the 71 at 2600 is after the trill.
    assert match_ornaments(played, reference, pairs, {1: "trill-mark"}) == {1: 1, 3: 1, 4: 1}
    assert match_ornaments(played, reference, pairs, {}) == {}


def test_trill_in_a_practice_is_not_counted_as_extra_notes():
    steps = [("C", 4), ("E", 4), ("G", 4), ("C", 5), ("B", 4), ("G", 4), ("F", 4), ("D", 4)]
    bar1 = "".join(_note(s, o, 4) for s, o in steps)
    bar2 = _note("A", 4, 16, extra=TRILL) + _note("F", 4, 8) + _note("D", 4, 8)
    content = _score(bar1, bar2, bar1)
    score = import_score(content)

    played = [(n.pitch, n.onset) for n in score.notes]
    trill_start = next(n.onset for n, i in zip(score.notes, score.info) if i.ornament)
    played += [(71 if k % 2 else 69, trill_start + 100.0 * k) for k in range(1, 9)]
    played.append((40, trill_start + 450.0))  # a genuinely wrong extra note
    notes = _events(sorted(played, key=lambda item: item[1]))

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        service = ReferenceIngestionService(db)
        result = service.ingest_reference_file("piece.musicxml", content)
        assert (result.status, result.note_count) == ("ingested", len(score.notes))
        assert service.ingest_reference_file("broken.musicxml", b"nope").status == "failed"
        assert db.scalar(select(ReferencePiece)).timing_metadata["measure_starts_ms"] == [0.0, 2000.0, 4000.0]
        trilled = db.scalar(select(ReferenceNote).where(ReferenceNote.ornament.is_not(None)))
        assert (trilled.pitch, trilled.onset_beat) == (69, 4.0)

        practice = PracticeSession(filename="p.mid", duration_ms=6000.0)
        db.add(practice)
        db.flush()
        assert analyze_practice(db, practice=practice, notes=notes) == 1
        stats = db.scalar(select(Segment)).aggregate_stats
        assert (stats["missed_count"], stats["ornament_note_count"], stats["extra_count"]) == (0, 8, 1)
        absorbed = db.scalars(select(PerformanceNote).where(PerformanceNote.ornament_ref_note_index.is_not(None))).all()
        assert {row.ornament_ref_note_index for row in absorbed} == {trilled.note_index}
        assert all(row.mapped_ref_note_index is None for row in absorbed)
    engine.dispose()


def _score_with(parts: str) -> bytes:
    ids = [f"P{i + 1}" for i in range(parts.count("<part "))]
    listed = "".join(f'<score-part id="{i}"><part-name>x</part-name></score-part>' for i in ids)
    return f'<score-partwise version="3.1"><part-list>{listed}</part-list>{parts}</score-partwise>'.encode()


def _bar(*notes: str) -> str:
    return (
        '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>'
        f'</attributes>{"".join(notes)}</measure>'
    )


def _whole(octave: int, staff: str = "") -> str:
    return f"<note><pitch><step>C</step><octave>{octave}</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>{staff}</note>"


def test_hands_come_from_staves_or_from_two_parts():
    staves = _bar(_whole(5, "<staff>1</staff>"), "<backup><duration>4</duration></backup>", _whole(3, "<staff>2</staff>"))
    one_part = import_score(_score_with(f'<part id="P1">{staves}</part>'))
    two_parts = import_score(_score_with(f'<part id="P1">{_bar(_whole(5))}</part><part id="P2">{_bar(_whole(3))}</part>'))
    single_line = import_score(_score_with(f'<part id="P1">{_bar(_whole(5))}</part>'))
    for score in (one_part, two_parts):
        assert [(note.pitch, info.staff) for note, info in zip(score.notes, score.info)] == [(48, 2), (72, 1)]
    assert [info.staff for info in single_line.info] == [None]

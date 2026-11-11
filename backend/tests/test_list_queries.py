"""List endpoints: identical output to the per-row reference computation, and a
query count that does not grow with the number of rows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_db
from app.db.models import Base, PracticeSession, ReferencePiece, Segment
from app.main import create_app
from app.schemas.note import AggregateStats


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite://", future=True, connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(engine)
    app = create_app()

    def _get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    return TestClient(app), Session, engine


def _stats(accuracy: float) -> dict:
    return AggregateStats(accuracy_percent=accuracy, note_count=10, notes_per_second=3.0).model_dump()


def _populate(Session, n_practices: int, n_references: int) -> None:
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with Session() as db:
        refs = [
            ReferencePiece(
                id=f"ref-{i}",
                title=f"Piece {i}",
                composer="C",
                filename=f"ref{i}.mid",
                file_sha256=f"r{i:03d}",
                coarse_seed_signature=[],
                aggregate_stats=_stats(50.0 + i) if i % 2 == 0 else None,
                created_at=base + timedelta(minutes=i),
            )
            for i in range(n_references)
        ]
        db.add_all(refs)
        practices = [
            PracticeSession(
                id=f"prac-{i}",
                performed_at=base + timedelta(days=i),
                filename=f"p{i}.mid",
                duration_ms=1000.0,
                file_sha256=f"p{i:03d}",
                aggregate_stats=_stats(60.0 + i) if i % 3 else None,
            )
            for i in range(n_practices)
        ]
        db.add_all(practices)
        db.flush()
        # Every practice plays several references, some twice (two takes);
        # every third practice has no segments at all.
        for i in range(n_practices):
            if i % 3 == 2:
                continue
            for j in range(n_references):
                if (i + j) % 2:
                    continue
                for take in range(2 if j % 3 == 0 else 1):
                    db.add(
                        Segment(
                            practice_id=f"prac-{i}",
                            reference_id=f"ref-{j}",
                            start_time=1000.0 * take + j,
                            end_time=1000.0 * take + j + 500,
                            aggregate_stats=_stats(10.0 * i + j + take) if (i + j + take) % 5 else None,
                        )
                    )
        db.commit()


def _oracle_practices(Session, limit: int, offset: int) -> list[dict]:
    """The original per-row implementation."""
    with Session() as db:
        rows = db.scalars(
            select(PracticeSession)
            .order_by(PracticeSession.performed_at.desc(), PracticeSession.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        out = []
        for p in rows:
            count = int(
                db.scalar(select(func.count(func.distinct(Segment.reference_id))).where(Segment.practice_id == p.id))
                or 0
            )
            agg = AggregateStats(**p.aggregate_stats) if p.aggregate_stats else None
            out.append(
                {
                    "practice_id": p.id,
                    "detected_references_count": count,
                    "note_count": int(agg.note_count) if agg else 0,
                    "accuracy_percent": agg.accuracy_percent if agg else None,
                }
            )
        return out


def _oracle_references(Session, limit: int, offset: int) -> list[dict]:
    with Session() as db:
        rows = db.scalars(
            select(ReferencePiece)
            .order_by(ReferencePiece.created_at.desc(), ReferencePiece.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        out = []
        for r in rows:
            times = int(
                db.scalar(select(func.count(func.distinct(Segment.practice_id))).where(Segment.reference_id == r.id))
                or 0
            )
            latest = db.scalar(
                select(Segment.aggregate_stats)
                .join(PracticeSession, PracticeSession.id == Segment.practice_id)
                .where(Segment.reference_id == r.id)
                .order_by(PracticeSession.performed_at.desc(), Segment.start_time.desc())
                .limit(1)
            )
            agg = AggregateStats(**r.aggregate_stats) if r.aggregate_stats else None
            out.append(
                {
                    "reference_id": r.id,
                    "times_performed": times,
                    "accuracy_percent": agg.accuracy_percent if agg else None,
                    "latest_accuracy_percent": AggregateStats(**latest).accuracy_percent if latest else None,
                }
            )
        return out


def _count_queries(engine, fn):
    statements: list[str] = []

    def _on_execute(conn, cursor, statement, params, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _on_execute)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", _on_execute)
    return result, len(statements)


def _pick(items: list[dict], keys) -> list[dict]:
    return [{k: item[k] for k in keys} for item in items]


def test_list_practices_matches_per_row_computation(env):
    client, Session, _ = env
    _populate(Session, n_practices=9, n_references=6)
    for limit, offset in [(25, 0), (4, 0), (4, 4), (4, 8)]:
        body = client.get(f"/api/practices?limit={limit}&offset={offset}").json()
        expected = _oracle_practices(Session, limit, offset)
        keys = ["practice_id", "detected_references_count", "note_count", "accuracy_percent"]
        assert _pick(body["items"], keys) == expected
        assert body["total"] == 9
    # Sanity: the fixture exercises zero, one-take and repeated-reference cases.
    counts = {i["detected_references_count"] for i in client.get("/api/practices").json()["items"]}
    assert 0 in counts and max(counts) >= 2


def test_list_references_matches_per_row_computation(env):
    client, Session, _ = env
    _populate(Session, n_practices=9, n_references=7)
    for limit, offset in [(25, 0), (3, 0), (3, 3), (3, 6)]:
        body = client.get(f"/api/references?limit={limit}&offset={offset}").json()
        expected = _oracle_references(Session, limit, offset)
        keys = ["reference_id", "times_performed", "accuracy_percent", "latest_accuracy_percent"]
        assert _pick(body["items"], keys) == expected
    items = client.get("/api/references").json()["items"]
    assert any(i["latest_accuracy_percent"] is not None for i in items)
    assert any(i["latest_accuracy_percent"] is None for i in items)
    assert any(i["times_performed"] > 1 for i in items)


def test_list_query_counts_do_not_grow_with_rows(env):
    client, Session, engine = env
    _populate(Session, n_practices=3, n_references=3)
    _, practices_small = _count_queries(engine, lambda: client.get("/api/practices"))
    _, references_small = _count_queries(engine, lambda: client.get("/api/references"))

    with Session() as db:
        db.query(Segment).delete()
        db.query(PracticeSession).delete()
        db.query(ReferencePiece).delete()
        db.commit()
    _populate(Session, n_practices=12, n_references=12)
    r1, practices_large = _count_queries(engine, lambda: client.get("/api/practices"))
    r2, references_large = _count_queries(engine, lambda: client.get("/api/references"))

    assert len(r1.json()["items"]) == 12 and len(r2.json()["items"]) == 12
    assert practices_large == practices_small
    assert references_large == references_small
    assert practices_large <= 3
    assert references_large <= 4


def test_segment_performance_404s_when_practice_row_is_missing(env):
    """The segment endpoint reads the practice for its filename. SQLite does not
    enforce the foreign key here, so an orphaned segment is answered with a 404
    rather than a 500."""
    client, Session, _ = env
    _populate(Session, n_practices=1, n_references=1)
    with Session() as db:
        orphan = Segment(practice_id="ghost", reference_id="ref-0", start_time=0.0, end_time=500.0)
        db.add(orphan)
        db.commit()
        orphan_id = orphan.id
        valid_id = db.scalars(select(Segment.id).where(Segment.practice_id == "prac-0")).first()

    response = client.get(f"/api/practices/ghost/segments/{orphan_id}/performance")
    assert response.status_code == 404
    assert response.json()["error"] == "practice_not_found"

    # A segment whose practice exists is unaffected by the new lookup.
    valid = client.get(f"/api/practices/prac-0/segments/{valid_id}/performance")
    assert valid.status_code == 200
    assert valid.json()["practice_filename"] == "p0.mid"
    assert valid.json()["reference_title"] == "Piece 0"

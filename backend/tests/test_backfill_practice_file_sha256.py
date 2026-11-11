from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, PracticeSession

_SPEC = importlib.util.spec_from_file_location(
    "backfill_practice_file_sha256",
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_practice_file_sha256.py",
)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_backfill_fills_existing_files_and_skips_missing_and_duplicates(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(engine)
    a, b, dup = tmp_path / "a.mid", tmp_path / "b.mid", tmp_path / "dup.mid"
    a.write_bytes(b"aaa")
    b.write_bytes(b"bbb")
    dup.write_bytes(b"aaa")
    with sessionmaker(bind=engine)() as db:
        for pid, name, path in [
            ("1", "a", a), ("2", "b", b), ("3", "gone", tmp_path / "gone.mid"), ("4", "dup", dup),
        ]:
            db.add(PracticeSession(id=pid, filename=name, duration_ms=1.0, audio_url=str(path)))
        db.add(PracticeSession(id="5", filename="nourl", duration_ms=1.0, audio_url=None))
        db.commit()
        counts = _MODULE.backfill(db)
        assert counts == {"filled": 2, "missing_file": 2, "duplicate": 1, "already_set": 0}
        assert db.get(PracticeSession, "1").file_sha256 == hashlib.sha256(b"aaa").hexdigest()
        assert db.get(PracticeSession, "3").file_sha256 is None
        assert db.get(PracticeSession, "4").file_sha256 is None
        assert _MODULE.backfill(db)["filled"] == 0

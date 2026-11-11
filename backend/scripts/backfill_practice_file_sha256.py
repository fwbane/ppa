#!/usr/bin/env python3
"""Fill PracticeSession.file_sha256 for existing rows whose MIDI file still exists.

Rows whose file is gone are left NULL. If two rows share identical file bytes
(a true duplicate), only the first keeps the hash (the column is unique); the
rest are reported and left NULL.

Run as `python scripts/backfill_practice_file_sha256.py`.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PracticeSession  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402


def backfill(session) -> dict[str, int]:
    counts = {"filled": 0, "missing_file": 0, "duplicate": 0, "already_set": 0}
    taken = {h for h in session.scalars(select(PracticeSession.file_sha256)).all() if h}
    for practice in session.scalars(select(PracticeSession).order_by(PracticeSession.performed_at)).all():
        if practice.file_sha256:
            counts["already_set"] += 1
            continue
        if not practice.audio_url or not Path(practice.audio_url).is_file():
            counts["missing_file"] += 1
            continue
        digest = hashlib.sha256(Path(practice.audio_url).read_bytes()).hexdigest()
        if digest in taken:
            print(f"Duplicate content, leaving NULL: practice {practice.id} ({practice.filename})")
            counts["duplicate"] += 1
            continue
        practice.file_sha256 = digest
        taken.add(digest)
        counts["filled"] += 1
    session.commit()
    return counts


def main() -> None:
    session = get_session_factory()()
    try:
        print(backfill(session))
    finally:
        session.close()


if __name__ == "__main__":
    main()

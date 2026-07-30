#!/usr/bin/env python3
"""One-off backfill for PracticeSession.performed_at on rows uploaded before
the app inferred the practice date from the filename/browser mtime -- those
rows are stuck at server upload time. New uploads infer this themselves (see
practices.py's _infer_performed_at); this only re-derives from the filename,
since the original file's mtime isn't recoverable after the fact.

Run as `python scripts/backfill_performed_at_from_filename.py`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import PracticeSession  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402

_FILENAME_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?:[_\-]|\.|$)")


def _parse_date_from_filename(filename: str) -> datetime | None:
    match = _FILENAME_DATE_RE.match(filename)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        return None


def main() -> None:
    session = get_session_factory()()
    try:
        practices = session.scalars(select(PracticeSession)).all()
        updated = 0
        for practice in practices:
            parsed = _parse_date_from_filename(practice.filename)
            if parsed is None:
                continue
            print(f"{practice.filename}: {practice.performed_at} -> {parsed}")
            practice.performed_at = parsed
            updated += 1
        session.commit()
        print(f"Updated {updated} of {len(practices)} practice(s).")
    finally:
        session.close()


if __name__ == "__main__":
    main()

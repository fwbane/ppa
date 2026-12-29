#!/usr/bin/env python3
"""Ingest every MIDI file in a directory as a practice session.

Reuses the same segmentation/alignment/aggregate-stats logic as the
POST /practices/upload endpoint (app.services.practice_ingestion_service.analyze_practice),
just reading files already on disk instead of an HTTP upload. Existing
PracticeSession rows are matched by filename, so rerunning the script
skips files already ingested. Files without notes are skipped as well, and
the database is created if it does not exist yet.

Pieces are only recognized if their references are in the library, so upload
those first; with none there the script stops, unless --drills-only is given
(scales and arpeggios need no references).

Run as `python scripts/ingest_practices_from_directory.py [directory]`
(defaults to data/performance at the repo root).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.migrate import run_migrations_to_head  # noqa: E402
from app.db.models import PracticeSession, ReferencePiece  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.services.midi_processor import MidiProcessingError, MidiProcessor  # noqa: E402
from app.services.practice_ingestion_service import analyze_practice, infer_performed_at  # noqa: E402

DEFAULT_DIRECTORY = Path(__file__).resolve().parents[2] / "data" / "performance"
MIDI_SUFFIXES = {".mid", ".midi"}


def _file_created_at(path: Path) -> float:
    """Earliest OS-reported timestamp for a file.

    Linux has no reliable birth time via os.stat, so this falls back to
    st_ctime (inode metadata change time) -- still a better guess than
    st_mtime for files that were just copied into place, since copying
    across filesystems (as with a fresh `cp` into data/performance) can
    reset mtime to the copy time.
    """
    stat = path.stat()
    return getattr(stat, "st_birthtime", stat.st_ctime)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("directory", nargs="?", type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument("--drills-only", action="store_true", help="run even with no references in the library")
    args = parser.parse_args(argv)
    directory = args.directory.resolve()
    run_migrations_to_head()
    midi_paths = sorted(p for p in directory.iterdir() if p.suffix.lower() in MIDI_SUFFIXES)
    print(f"Found {len(midi_paths)} MIDI file(s) in {directory}")

    session = get_session_factory()()
    try:
        pieces = session.scalar(select(ReferencePiece.id).where(ReferencePiece.pattern_family.is_(None)).limit(1))
        if pieces is None and not args.drills_only:
            print("No references in the library: upload them first, or pass --drills-only.")
            return 1
        existing_filenames = set(session.scalars(select(PracticeSession.filename)).all())
        ingested = skipped = failed = 0
        for path in midi_paths:
            if path.name in existing_filenames:
                print(f"skip (already ingested): {path.name}")
                skipped += 1
                continue

            file_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
            duplicate_id = session.scalar(
                select(PracticeSession.id).where(PracticeSession.file_sha256 == file_sha256).limit(1)
            )
            if duplicate_id is not None:
                print(f"duplicate of {duplicate_id}: {path.name}")
                skipped += 1
                continue

            try:
                notes, metadata = MidiProcessor(str(path)).extract_notes_with_metadata()
            except MidiProcessingError as exc:
                print(f"failed ({exc.message}): {path.name}")
                failed += 1
                continue

            if not notes:
                print(f"skip (empty recording): {path.name}")
                skipped += 1
                continue

            practice = PracticeSession(
                filename=path.name,
                duration_ms=metadata.total_duration_ms,
                audio_url=str(path),
                file_sha256=file_sha256,
                performed_at=infer_performed_at(path.name, None, file_created_at=_file_created_at(path)),
            )
            session.add(practice)
            session.flush()

            segment_count = analyze_practice(session, practice=practice, notes=notes)
            session.commit()
            print(f"ingested: {path.name} ({len(notes)} notes, {segment_count} segment(s))", flush=True)
            existing_filenames.add(path.name)
            ingested += 1

        print(f"Done. ingested={ingested} skipped={skipped} failed={failed}")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

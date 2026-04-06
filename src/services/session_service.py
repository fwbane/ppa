"""Session orchestration service."""

import shutil
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status

from ..common import get_logger
from ..repositories import ReferenceRepository, SessionRepository
from ..session import Session
from ..settings import PERFORMANCE_DATA_DIR

logger = get_logger(__name__)


class SessionService:
    """Coordinates session upload, analysis and retrieval workflows."""

    def __init__(
        self,
        session_repo: SessionRepository,
        reference_repo: ReferenceRepository,
    ) -> None:
        self.session_repo = session_repo
        self.reference_repo = reference_repo

    def list_sessions(self) -> list[dict[str, Any]]:
        return self.session_repo.list()

    def get_session(self, session_id: int) -> dict[str, Any]:
        session_data = self.session_repo.get(session_id)
        if not session_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session {session_id} not found",
            )
        return session_data

    def upload_and_analyze(self, file: UploadFile) -> dict[str, Any]:
        if not file.filename or not file.filename.endswith((".mid", ".midi")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File must be a MIDI file (.mid or .midi)",
            )

        existing_session = self.session_repo.get_by_filename(file.filename)
        existing_session_id = existing_session["id"] if existing_session else None

        performance_dir = Path(PERFORMANCE_DATA_DIR)
        performance_dir.mkdir(parents=True, exist_ok=True)
        saved_file_path = performance_dir / file.filename

        if not saved_file_path.exists():
            with saved_file_path.open("wb") as saved_file:
                shutil.copyfileobj(file.file, saved_file)
            logger.info("Uploaded file saved to: %s", saved_file_path)

        reference_library = self.reference_repo.list()
        if not reference_library:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No references found in database. Please add references first.",
            )

        session = Session(
            performance_file_path=str(saved_file_path),
            session_id=existing_session_id,
            skip_auto_save=True,
        )
        if not session.performance_notes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to load notes from MIDI file",
            )

        session.scan_and_identify(reference_library)
        session.create_performances(reference_library)
        session.process_all_results()
        session_id = session.save_to_db(
            self.session_repo.db_path, original_filename=str(saved_file_path)
        )
        if not session_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save session to database",
            )

        return {
            "id": session_id,
            "session_id": session_id,
            "filename": file.filename,
            "duration": session.duration,
            "spans_count": len(session.detected_spans),
            "message": (
                "Session analyzed and updated successfully"
                if existing_session_id
                else "Session analyzed and saved successfully"
            ),
        }

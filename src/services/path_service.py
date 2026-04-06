"""Filesystem/path helpers used by services."""

import os

from fastapi import HTTPException, status


def resolve_session_file_path(session_filename: str) -> str:
    """Resolve persisted session filename into an existing local path."""
    if os.path.isabs(session_filename) and os.path.exists(session_filename):
        return session_filename

    if os.path.exists(session_filename):
        return session_filename

    performance_dir_path = os.path.join(
        "data", "performance", os.path.basename(session_filename)
    )
    if os.path.exists(performance_dir_path):
        return performance_dir_path

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Session file not found: {session_filename}. Please re-upload the session file.",
    )

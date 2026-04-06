"""Shared service dependencies for routers."""

from ..repositories import ReferenceRepository, SessionRepository
from ..settings import DB_PATH
from ..services import ReferenceService, SessionService, SpanService, VisualizationService

session_repo = SessionRepository(DB_PATH)
reference_repo = ReferenceRepository(DB_PATH)

session_service = SessionService(session_repo=session_repo, reference_repo=reference_repo)
reference_service = ReferenceService(reference_repo=reference_repo, session_repo=session_repo)
span_service = SpanService(session_repo=session_repo, reference_repo=reference_repo)
visualization_service = VisualizationService(session_repo=session_repo, reference_repo=reference_repo)

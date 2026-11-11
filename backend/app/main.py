"""FastAPI entrypoint."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.practices import router as practices_router
from app.api.routes.references import router as references_router
from app.core.config import get_settings, validate_settings_on_startup
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, install_request_logging
from app.db.migrate import run_migrations_to_head
from app.db.session import get_session_factory
from app.services.practice_ingestion_service import fail_interrupted_practices

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_settings_on_startup()
    run_migrations_to_head()
    _fail_interrupted_practices()
    yield


def _fail_interrupted_practices() -> None:
    """Practices still 'processing' at startup lost their background task."""
    db = get_session_factory()()
    try:
        count = fail_interrupted_practices(db)
        db.commit()
    finally:
        db.close()
    if count:
        logger.warning("practices_marked_interrupted count=%s", count)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging("DEBUG" if settings.debug else "INFO")
    app = FastAPI(
        title=settings.service_name,
        version=settings.service_version,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)
    install_request_logging(app)
    app.include_router(references_router, prefix=settings.api_prefix)
    app.include_router(practices_router, prefix=settings.api_prefix)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        current_settings = get_settings()
        return {
            "status": "ok",
            "service": current_settings.service_name,
            "version": current_settings.service_version,
            "environment": current_settings.environment,
        }

    return app


app = create_app()

"""FastAPI app composition layer.

Routes are organized by domain and heavy orchestration is delegated to services.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .common import get_logger
from .db_manager import init_db
from .routers import (
    references_router,
    sessions_router,
    system_router,
    visualizations_router,
)
from .settings import CORS_ALLOW_ORIGINS, DB_PATH
from .version import __version__

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize database and shared infrastructure."""
    init_db(DB_PATH)
    logger.info("Database initialized")
    yield


app = FastAPI(
    title="Piano Practice Analyzer API",
    description="API for analyzing piano practice sessions",
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOW_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(system_router)
app.include_router(sessions_router)
app.include_router(visualizations_router)
app.include_router(references_router)

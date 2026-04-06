"""FastAPI routers for domain endpoints."""

from .references import router as references_router
from .sessions import router as sessions_router
from .system import router as system_router
from .visualizations import router as visualizations_router

__all__ = [
    "references_router",
    "sessions_router",
    "system_router",
    "visualizations_router",
]

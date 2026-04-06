"""System-level and health endpoints."""

from fastapi import APIRouter

from ..version import __version__

router = APIRouter(tags=["system"])


@router.get("/")
async def root() -> dict[str, str]:
    return {"message": "Piano Practice Analyzer API", "version": __version__}


@router.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "healthy"}

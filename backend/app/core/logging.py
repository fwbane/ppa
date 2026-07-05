"""Logging and request-observability setup."""

from __future__ import annotations

import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request

_LOGGING_CONFIGURED = False
logger = logging.getLogger("app.request")


def configure_logging(level: str = "INFO") -> None:
    """Initialize process logging once."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED:
        return
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    _LOGGING_CONFIGURED = True


def install_request_logging(app: FastAPI) -> None:
    """Add request-id propagation and request completion logs."""

    @app.middleware("http")
    async def _request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or str(uuid4())
        start = time.perf_counter()
        request.state.request_id = request_id

        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000.0, 3)
        response.headers["x-request-id"] = request_id
        logger.info(
            "request_completed method=%s path=%s status_code=%s duration_ms=%s request_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
        )
        return response

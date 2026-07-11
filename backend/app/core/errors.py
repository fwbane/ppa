"""Centralized API error types and FastAPI exception handlers."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class DomainError(Exception):
    """Base domain exception mapped to a stable API error payload."""

    def __init__(self, *, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class NotFoundError(DomainError):
    """Domain entity lookup failed."""

    def __init__(self, *, code: str, message: str):
        super().__init__(code=code, message=message, status_code=404)


class ValidationDomainError(DomainError):
    """Domain/request data failed semantic validation."""

    def __init__(self, *, code: str, message: str):
        super().__init__(code=code, message=message, status_code=400)


class ProcessingError(DomainError):
    """Runtime processing for valid request failed."""

    def __init__(self, *, code: str, message: str, status_code: int = 422):
        super().__init__(code=code, message=message, status_code=status_code)


def install_error_handlers(app: FastAPI) -> None:
    """Attach standardized exception handlers to the app."""

    @app.exception_handler(DomainError)
    async def _handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # exc.errors() can include raw exception instances in "ctx" (e.g. from
        # a model_validator raising ValueError), which json.dumps can't
        # serialize directly -- jsonable_encoder converts those safely.
        return JSONResponse(
            status_code=422,
            content={
                "error": "request_validation_error",
                "message": "Request validation failed.",
                "details": jsonable_encoder(exc.errors()),
            },
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled request error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "message": "Internal server error."},
        )

"""How errors reach the visitor: the pipeline's own messages, never a stack trace."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from easymigrate.core.errors import EasyMigrateError, SchemaError
from easymigrate.core.project import StageInputMissing
from easymigrate.ui.app import _sanitized_errors


def install(app: FastAPI) -> None:
    async def message_as_400(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    for error_type in (EasyMigrateError, SchemaError, StageInputMissing):
        app.add_exception_handler(error_type, message_as_400)

    async def validation(_request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ValidationError)
        errors = _sanitized_errors(exc.errors(include_url=False, include_input=False))
        return JSONResponse(status_code=422, content={"detail": errors})

    async def request_validation(_request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        return JSONResponse(status_code=422, content={"detail": _sanitized_errors(exc.errors())})

    app.add_exception_handler(ValidationError, validation)
    app.add_exception_handler(RequestValidationError, request_validation)

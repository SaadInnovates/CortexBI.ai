"""Domain errors and RFC 7807 ``application/problem+json`` responses.

Services raise :class:`AppError` subclasses; handlers turn them (and FastAPI's
own HTTP/validation errors) into a uniform problem document, so clients never
see stack traces or framework-specific error shapes.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"


class AppError(Exception):
    status = 400
    code = "bad_request"
    title = "Bad request"

    def __init__(self, detail: str | None = None, **extra: Any) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.extra = extra


class Unauthorized(AppError):
    status, code, title = 401, "unauthorized", "Authentication required"


class Forbidden(AppError):
    status, code, title = 403, "forbidden", "You do not have permission to do this"


class NotFound(AppError):
    """Also used for resources in other workspaces: never reveal that they exist."""

    status, code, title = 404, "not_found", "Resource not found"


class Conflict(AppError):
    status, code, title = 409, "conflict", "Conflict"


class PayloadTooLarge(AppError):
    status, code, title = 413, "payload_too_large", "Payload too large"


class UnsupportedMedia(AppError):
    status, code, title = 415, "unsupported_media_type", "Unsupported file type"


class ServiceUnavailable(AppError):
    status, code, title = 503, "service_unavailable", "Service unavailable"


class BudgetExceeded(AppError):
    status = 402
    code = "ai_budget_exceeded"
    title = "AI budget reached"


class RateLimited(AppError):
    status, code, title = 429, "rate_limited", "Too many requests"


class InvalidRecipientsProblem(AppError):
    status, code, title = 422, "invalid_recipients", "Invalid recipients"


def problem(status: int, code: str, title: str, detail: str, request: Request, **extra: Any) -> JSONResponse:
    body = {
        "type": f"https://cortexbi.dev/problems/{code}",
        "title": title,
        "status": status,
        "detail": detail,
    }
    body["instance"] = request.url.path
    body.update(extra)
    headers = {"Retry-After": str(extra["retry_after"])} if "retry_after" in extra else None
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return problem(exc.status, exc.code, exc.title, exc.detail, request, **exc.extra)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": [str(p) for p in e.get("loc", ())], "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return problem(
            422, "validation_error", "Invalid request", "Request validation failed", request, errors=errors
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return problem(exc.status_code, "http_error", str(exc.detail), str(exc.detail), request)

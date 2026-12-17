"""Error taxonomy (case study section 7.9). Every error carries a code and the correlation id."""
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import context
from .logging import log


class AppError(Exception):
    status = 500
    code = "INTERNAL"

    def __init__(self, message: str = "", code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message or self.code
        if code:
            self.code = code
        if status:
            self.status = status


class NotFound(AppError):
    status, code = 404, "NOT_FOUND"


class Conflict(AppError):
    status, code = 409, "DB_CONFLICT"


class Forbidden(AppError):
    status, code = 403, "AUTH_FORBIDDEN"


class Unauthorized(AppError):
    status, code = 401, "AUTH_INVALID"


class ValidationFailed(AppError):
    status, code = 422, "VALIDATION_ERROR"


class DependencyError(AppError):
    status, code = 503, "DEP_UNAVAILABLE"


class GuardrailBlocked(AppError):
    status, code = 422, "GUARDRAIL_BLOCKED"


def _body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "correlation_id": context.correlation_id.get()}}


def install_handlers(app) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        if exc.status >= 500:
            log("request.failed", 40, error_code=exc.code, operation=f"{request.method} {request.url.path}")
        return JSONResponse(_body(exc.code, exc.message), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = [".".join(str(p) for p in e["loc"]) for e in exc.errors()]
        return JSONResponse(_body("VALIDATION_ERROR", f"invalid fields: {', '.join(fields)}"), status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log("request.unhandled_exception", 40, error_code="INTERNAL",
            operation=f"{request.method} {request.url.path}", exception=type(exc).__name__)
        return JSONResponse(_body("INTERNAL", "unexpected error"), status_code=500)

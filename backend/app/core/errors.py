"""Единый формат ошибок API: {"error": {"code", "message", "details"}}.

Бизнес-код бросает AppError-наследников; HTTPException, ошибки валидации и
необработанные исключения приводятся к тому же формату app-level обработчиками.
"""

from typing import Any, ClassVar

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
<<<<<<< HEAD
from sqlalchemy.exc import IntegrityError
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import settings

log = structlog.get_logger(__name__)


class AppError(Exception):
    status_code: ClassVar[int] = 400
    code: ClassVar[str] = "bad_request"
    message: ClassVar[str] = "Bad request"

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        clear_cookies: tuple[str, ...] = (),
    ) -> None:
        self.detail = message or self.message
        self.details = details or {}
        self.headers = headers
        # Какие cookies удалить в ответе (протухшая сессия → чистим клиента).
        self.clear_cookies = clear_cookies
        super().__init__(self.detail)


class InvalidCredentials(AppError):
    status_code = 401
    code = "invalid_credentials"
    message = "Invalid hotel, email or password"


class AccountLocked(AppError):
    status_code = 401
    code = "account_locked"
    message = "Too many failed attempts. Try again later"


class NotAuthenticated(AppError):
    status_code = 401
    code = "not_authenticated"
    message = "Authentication required"


class CsrfFailed(AppError):
    status_code = 403
    code = "csrf_failed"
    message = "CSRF token missing or invalid"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"
    message = "Not enough permissions"


class NotFound(AppError):
    status_code = 404
    code = "not_found"
    message = "Not found"


class Conflict(AppError):
    status_code = 409
    code = "conflict"
    message = "Conflict"


class WeakPassword(AppError):
    status_code = 422
    code = "weak_password"
    message = "Password does not meet the policy"


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"
    message = "Too many requests"


_HTTP_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    429: "rate_limited",
}


def error_body(code: str, message: str, details: dict[str, Any] | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}}}


async def _app_error(request: Request, exc: AppError) -> JSONResponse:
    response = JSONResponse(
        error_body(exc.code, exc.detail, exc.details),
        status_code=exc.status_code,
        headers=exc.headers,
    )
    for name in exc.clear_cookies:
        response.delete_cookie(
            name, path="/", secure=settings.cookie_secure, samesite="strict"
        )
    return response


async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) else code
    return JSONResponse(
        error_body(code, message), status_code=exc.status_code, headers=exc.headers
    )


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Без поля input: стандартный ответ FastAPI эхом возвращает присланное значение —
    # а это может быть пароль.
    fields = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return JSONResponse(
        error_body("validation_error", "Request validation failed", {"fields": fields}),
        status_code=422,
    )


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled_error", path=request.url.path, method=request.method)
    return JSONResponse(error_body("internal_error", "Internal server error"), status_code=500)


<<<<<<< HEAD
# unique_violation, foreign_key_violation: гонка двух запросов (оба прошли проверку
# «такого номера ещё нет») или ссылка на уже удалённое — это конфликт, а не 500.
_CONFLICT_SQLSTATES = {"23505", "23503"}


async def _integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig.__cause__, "sqlstate", None)
    if sqlstate in _CONFLICT_SQLSTATES:
        log.info("integrity_conflict", path=request.url.path, sqlstate=sqlstate)
        return JSONResponse(
            error_body("conflict", "Conflicting concurrent change, retry"), status_code=409
        )
    return await _unhandled_error(request, exc)


=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
def install_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
<<<<<<< HEAD
    app.add_exception_handler(IntegrityError, _integrity_error)
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    app.add_exception_handler(Exception, _unhandled_error)

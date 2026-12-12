"""Structured application exceptions and FastAPI exception handlers."""

from __future__ import annotations

import math
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.input_safety import scrub_surrogates


class AppError(Exception):
    """Base structured domain/security error."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


class SecurityError(AppError):
    """Security policy violation (path traversal, SSRF, ZIP bomb, macro, etc.)."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, code=code, message=message, details=details)


class ConflictError(AppError):
    """409 Conflict (optimistic locking mismatch or duplicate detection)."""

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=409, code=code, message=message, details=details)


class NotFoundError(AppError):
    """404 Resource not found."""

    def __init__(self, resource: str, resource_id: str | None = None) -> None:
        msg = f"{resource} 不存在" if not resource_id else f"{resource} ({resource_id}) 不存在"
        super().__init__(status_code=404, code="NOT_FOUND", message=msg)


def _sanitize_json_value(value: Any, _depth: int = 0) -> Any:
    """Recursively sanitize values for UTF-8 JSON safety.

    Handles non-finite floats (NaN/Inf), raw bytes, exception instances and (Reaudit4 M-03) lone
    UTF-16 surrogates in strings / dict keys, which Starlette's ``JSONResponse`` (ensure_ascii=False
    + ``.encode("utf-8")``) cannot encode and would otherwise turn a 422 into a 500.
    """
    if _depth > 64:
        return scrub_surrogates(str(value))
    if isinstance(value, str):
        return scrub_surrogates(value)
    if isinstance(value, float):
        return str(value) if not math.isfinite(value) else value
    if isinstance(value, dict):
        return {scrub_surrogates(str(k)): _sanitize_json_value(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(v, _depth + 1) for v in value]
    if isinstance(value, BaseException):
        return scrub_surrogates(str(value))
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        payload: dict[str, Any] = {
            "error": {
                "code": exc.code,
                "message": exc.message,
            }
        }
        if exc.details:
            payload["error"]["details"] = exc.details
        # Defense in depth: messages/details may echo user input (lone surrogates, NaN, bytes).
        return JSONResponse(
            status_code=exc.status_code,
            content=_sanitize_json_value(payload),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized = _sanitize_json_value(exc.errors())
        encoded = _sanitize_json_value(jsonable_encoder(sanitized))
        return JSONResponse(status_code=422, content={"detail": encoded})

    @app.exception_handler(UnicodeEncodeError)
    async def handle_unicode_encode_error(
        _request: Request, _exc: UnicodeEncodeError
    ) -> JSONResponse:
        # Reaudit4 M-03 (fix5-resume) last line of defense: text that is not UTF-8 encodable
        # (lone UTF-16 surrogates) can only originate from client input. Request schemas already
        # reject it (422); if any other entry point lets it reach SQLite / the filesystem, the
        # write session is rolled back and the client gets a controlled 422 instead of a 500.
        # The offending value is deliberately NOT echoed.
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "INVALID_UNICODE",
                    "message": "请求包含无法编码为 UTF-8 的字符（孤立 UTF-16 代理项）",
                }
            },
        )

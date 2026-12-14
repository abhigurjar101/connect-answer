"""The error envelope every host answers with (blueprint 01 §7, 02 §2.1, 13 §2; decision D25).

    {"success": false, "status": 400, "code": "validation_failed", "message": "...",
     "errors": [{"field": "email", "code": "value_error", "message": "..."}],
     "correlation_id": "...", "error": {"code": "...", "message": "..."}}

Validation failures are HTTP 400 `validation_failed` with one entry per field, never a raw
422. The `error` object repeats code and message for clients written before the envelope;
it goes once every client reads the envelope. Messages never echo input values.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm.exc import StaleDataError

from connect.platform.common.errors import ConnectError, TenantStateError


def _correlation(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or request.headers.get("x-request-id", ""))


def envelope(
    request: Request,
    *,
    status: int,
    code: str,
    message: str,
    errors: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "success": False,
        "status": status,
        "code": code,
        "message": message,
        "errors": errors or [],
        "correlation_id": _correlation(request),
        "error": {"code": code, "message": message},
    }
    return JSONResponse(status_code=status, content=body, headers=headers)


def field_errors(exc: RequestValidationError) -> list[dict[str, str]]:
    """`body.user.email` → `user.email`: the location without where it came from."""
    found: list[dict[str, str]] = []
    for item in exc.errors():
        location = [str(part) for part in item.get("loc", ())]
        if location and location[0] in ("body", "query", "path", "header", "cookie"):
            location = location[1:]
        found.append(
            {
                "field": ".".join(location) or "request",
                "code": str(item.get("type", "invalid")),
                # Pydantic messages describe the rule, not the input value.
                "message": str(item.get("msg", "is not valid")),
            }
        )
    return found


def install_envelope(app: FastAPI) -> None:
    @app.exception_handler(ConnectError)
    def handle_connect_error(request: Request, exc: ConnectError) -> JSONResponse:
        headers: dict[str, str] = {}
        if isinstance(exc, TenantStateError) and exc.retry_after is not None:
            headers["Retry-After"] = str(exc.retry_after)
        # The old 422 for our own validation errors becomes 400 too (01 §7).
        status = 400 if exc.status_code == 422 else exc.status_code
        return envelope(request, status=status, code=exc.code, message=exc.message, headers=headers)

    @app.exception_handler(StaleDataError)
    def handle_stale(request: Request, exc: StaleDataError) -> JSONResponse:
        # Two writers on one versioned row in the same instant: the later one loses (base (b)).
        return envelope(
            request,
            status=409,
            code="conflict",
            message="someone else changed this; reload it and try again",
        )

    @app.exception_handler(RequestValidationError)
    def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return envelope(
            request,
            status=400,
            code="validation_failed",
            message="some fields are not valid",
            errors=field_errors(exc),
        )

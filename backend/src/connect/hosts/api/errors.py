"""Map platform errors to JSON responses."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from connect.platform.common.errors import ConnectError


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ConnectError)
    def handle_connect_error(_request: Request, exc: ConnectError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

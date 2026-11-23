"""Map platform errors to the error envelope (decision D25)."""

from fastapi import FastAPI

from connect.hosts.api.envelope import install_envelope


def install_error_handlers(app: FastAPI) -> None:
    install_envelope(app)

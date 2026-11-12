"""Liveness and readiness."""

from fastapi import APIRouter
from sqlalchemy.orm import Session

from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import role_enforces_rls

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/")
def root() -> dict[str, str]:
    return {"name": "Connect Answer AI", "health": "/health", "docs": "/docs"}


def readiness(settings: Settings) -> dict[str, str]:
    session: Session = get_sessionmaker(settings)()
    try:
        if not role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
    finally:
        session.close()
    return {"status": "ready"}

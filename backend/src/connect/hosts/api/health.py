"""Liveness and readiness."""

from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.tenancy.context import role_enforces_rls

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/")
def root() -> dict[str, str]:
    return {"name": "Connect Answer AI", "health": "/health", "docs": "/docs"}


@router.get("/health/live")
def live() -> dict[str, str]:
    """The process is up. Never touches a database."""
    return {"status": "live"}


async def readiness(settings: Settings) -> dict[str, str]:
    """The control plane and the platform database answer. Never a tenant database: one
    broken tenant must not take the pod out of service (blueprint 01 §10, 20 §5.1)."""
    databases = get_databases(settings)
    session: AsyncSession = databases.control_plane()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
    finally:
        await session.close()
    platform = databases.platform()
    try:
        await platform.execute(text("SELECT 1"))
    finally:
        await platform.close()
    return {"status": "ready"}

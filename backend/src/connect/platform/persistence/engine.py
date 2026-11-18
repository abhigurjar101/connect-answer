"""Session factories for the shared databases (ADR-002), async.

`get_sessionmaker` is the control plane: people, memberships, the tenant registry and
billing. `get_platform_sessionmaker` is the platform database. A tenant's own data is reached
through `get_databases(settings).tenant(tenant_id)`.
"""

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import (
    Databases,
    forget_databases,
    get_databases,
    set_databases,
)


def get_engine(settings: Settings) -> AsyncEngine:
    return get_databases(settings).control_plane_engine


def get_sessionmaker(settings: Settings) -> async_sessionmaker[AsyncSession]:
    """The control-plane database."""
    return get_databases(settings).control_plane


def get_platform_sessionmaker(settings: Settings) -> async_sessionmaker[AsyncSession]:
    return get_databases(settings).platform


def dispose_engine() -> None:
    """Forget the process's databases (tests build a new app per test)."""
    forget_databases()


__all__ = [
    "Databases",
    "dispose_engine",
    "get_databases",
    "get_engine",
    "get_platform_sessionmaker",
    "get_sessionmaker",
    "set_databases",
]

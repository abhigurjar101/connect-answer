"""Session factories for the shared databases (ADR-002).

`get_sessionmaker` is the control plane: people, memberships, the tenant registry and
billing. `get_platform_sessionmaker` is the platform database. A tenant's own data is reached
through `get_databases(settings).tenant(tenant_id)`.
"""

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import Databases, get_databases, set_databases


def get_engine(settings: Settings) -> Engine:
    return get_databases(settings).control_plane_engine


def get_sessionmaker(settings: Settings) -> sessionmaker[Session]:
    """The control-plane database."""
    return get_databases(settings).control_plane


def get_platform_sessionmaker(settings: Settings) -> sessionmaker[Session]:
    return get_databases(settings).platform


def dispose_engine() -> None:
    set_databases(None)


__all__ = [
    "Databases",
    "dispose_engine",
    "get_databases",
    "get_engine",
    "get_platform_sessionmaker",
    "get_sessionmaker",
]

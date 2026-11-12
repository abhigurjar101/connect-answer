"""SQLAlchemy base class for platform and module tables."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared metadata for Alembic autogenerate."""

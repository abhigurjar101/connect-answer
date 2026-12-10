"""Reporting tables. They live in the tenant's own database (t_0042).

Only what a person saves: views and dashboards. No report's rows are ever stored here.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ViewRow(Base):
    __tablename__ = "reporting_saved_views"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    report_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    columns: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    sort: Mapped[str] = mapped_column(Text, nullable=False, default="")
    descending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class DashboardRow(Base):
    __tablename__ = "reporting_dashboards"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tiles: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)

"""The video visits table, in the tenant's own database (t_0083)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class PortalVideoVisitRow(Base):
    """A video visit: its room at the video vendor (named by the visit's id only), the
    patient's link, and when it started, was joined and ended. Nothing of the call."""

    __tablename__ = "portal_video_visits"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    appointment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    room_name: Mapped[str] = mapped_column(Text, nullable=False)
    room_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    link_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    joined_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    ended_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)

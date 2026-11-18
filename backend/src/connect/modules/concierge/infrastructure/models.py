"""Concierge tables.

These rows belong to the public website, not to a tenant, so they carry no tenant id
and no row-level security. Only the concierge module reads and writes them.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base


class VoiceCallRow(Base):
    __tablename__ = "concierge_voice_calls"
    __table_args__ = (
        CheckConstraint(
            "status IN ('requested', 'placed', 'failed')",
            name="concierge_voice_calls_status",
        ),
        Index("concierge_voice_calls_phone_idx", "phone", "created_at"),
        Index("concierge_voice_calls_created_idx", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    phone: Mapped[str] = mapped_column(Text, nullable=False)
    first_name: Mapped[str] = mapped_column(Text, nullable=False)
    consent_version: Mapped[str] = mapped_column(Text, nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    client_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    provider_call_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class LeadRow(Base):
    """Everyone who asked to be contacted, from any part of the website.

    `notified_at` stays empty until the team email went out, so a lead the email
    missed is easy to find. `status` is the team's own follow-up state.
    """

    __tablename__ = "concierge_leads"
    __table_args__ = (
        CheckConstraint(
            "source IN ('contact_form', 'chat', 'call_booking', 'voice_call')",
            name="concierge_leads_source",
        ),
        CheckConstraint(
            "status IN ('new', 'contacted', 'qualified', 'closed')",
            name="concierge_leads_status",
        ),
        Index("concierge_leads_created_idx", "created_at"),
        Index("concierge_leads_status_idx", "status", "created_at"),
        Index("concierge_leads_email_idx", "email"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str] = mapped_column(Text, nullable=False)
    company: Mapped[str] = mapped_column(Text, nullable=False)
    interest: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

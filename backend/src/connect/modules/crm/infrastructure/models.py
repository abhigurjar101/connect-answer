"""CRM tables. They live in the tenant's own database (t_0040).

An account names its directory record, its owner and the people at it by id, with no
foreign key into another module's table. An activity's notes are sealed.
"""

from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    LargeBinary,
    Text,
    Time,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class AccountRow(Base):
    __tablename__ = "crm_accounts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    directory_kind: Mapped[str] = mapped_column(Text, nullable=False)
    directory_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    owner_user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    territory: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tier: Mapped[str] = mapped_column(Text, nullable=False, default="b")
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quiet_alerted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class ContactRow(Base):
    __tablename__ = "crm_account_contacts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    account_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("crm_accounts.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    directory_person_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class ActivityRow(Base):
    __tablename__ = "crm_activities"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    account_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("crm_accounts.id"), nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    outcome: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    follow_up_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    contact_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("crm_account_contacts.id"), nullable=True
    )
    task_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    stop_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class PlanRow(Base):
    __tablename__ = "crm_visit_plans"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    rep_user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class StopRow(Base):
    __tablename__ = "crm_visit_stops"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    plan_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("crm_visit_plans.id"), nullable=False)
    account_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("crm_accounts.id"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    planned_at: Mapped[time | None] = mapped_column(Time, nullable=True)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    appointment_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    activity_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("crm_activities.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class GoalRow(Base):
    __tablename__ = "crm_goals"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    rep_user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    target: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class HistoryRow(Base):
    __tablename__ = "crm_status_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    record_kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SettingsRow(Base):
    __tablename__ = "crm_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    quiet_days: Mapped[int] = mapped_column(Integer, nullable=False)
    history_days: Mapped[int] = mapped_column(Integer, nullable=False)
    min_referrals: Mapped[int] = mapped_column(Integer, nullable=False)
    alerts: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)

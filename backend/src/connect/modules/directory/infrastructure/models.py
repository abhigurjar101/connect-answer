"""Directory tables. They live in the tenant's own database.

Until wave 1, step 3 they were Intake's `intake_doctors` and `intake_facilities` (t_0020
renamed them). Other modules keep an entry's id (Intake's orders keep `doctor_id` and
`facility_id`) without a foreign key: no module's table points into another's.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class DirectoryPersonRow(Base):
    """An outside person in the client's directory. Business contact details, in plain
    columns."""

    __tablename__ = "directory_people"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    first_name: Mapped[str] = mapped_column(Text, nullable=False)
    last_name: Mapped[str] = mapped_column(Text, nullable=False)
    credential: Mapped[str] = mapped_column(Text, nullable=False, default="")
    npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    specialty: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fax: Mapped[str] = mapped_column(Text, nullable=False, default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    line1: Mapped[str] = mapped_column(Text, nullable=False, default="")
    line2: Mapped[str] = mapped_column(Text, nullable=False, default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    zip: Mapped[str] = mapped_column(Text, nullable=False, default="")
    practice_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_preference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medicaid_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medicaid_state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    working_hours: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    rep_user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    pecos_enrolled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pecos_checked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class DirectoryPlaceRow(Base):
    """An outside place in the client's directory."""

    __tablename__ = "directory_places"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    npi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fax: Mapped[str] = mapped_column(Text, nullable=False, default="")
    line1: Mapped[str] = mapped_column(Text, nullable=False, default="")
    line2: Mapped[str] = mapped_column(Text, nullable=False, default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    zip: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_preference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medicaid_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    medicaid_state: Mapped[str] = mapped_column(Text, nullable=False, default="")
    working_hours: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    rep_user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    emergency_services: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class DirectoryPlaceGroupRow(Base):
    """A facility group (t_0079)."""

    __tablename__ = "directory_place_groups"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class DirectoryPlaceGroupMemberRow(Base):
    """A place in a facility group."""

    __tablename__ = "directory_place_group_members"

    group_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    place_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    added_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class DirectoryPersonPlaceRow(Base):
    """A doctor works at a place."""

    __tablename__ = "directory_person_places"

    person_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    place_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    main: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DirectoryExclusionCheckRow(Base):
    """One screening of a doctor against a public exclusion list, or a person's review of
    one (t_0091). Only added."""

    __tablename__ = "directory_exclusion_checks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    person_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    list_source: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    matches: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    list_date: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checked_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    checked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    review_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reviews_check_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)

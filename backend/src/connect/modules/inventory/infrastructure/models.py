"""Inventory tables. They live in the tenant's own database.

An allocation and a movement name the order and its item by id, with no foreign key into
orders' tables. The database refuses on hand below zero, allocated above on hand, a serial
unit in two places, and any change to a movement once written.
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Identity,
    Integer,
    SmallInteger,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ItemRow(Base):
    __tablename__ = "inventory_items"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    billing_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    manufacturer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    unit: Mapped[str] = mapped_column(Text, nullable=False, default="each")
    serialized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lot_tracked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reorder_point: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    unit_cost: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cost_currency: Mapped[str] = mapped_column(Text, nullable=False, default="")
    purchase_unit: Mapped[str] = mapped_column(Text, nullable=False, default="")
    units_per_purchase: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    photo_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    low_alerted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class LocationRow(Base):
    __tablename__ = "inventory_locations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    line1: Mapped[str] = mapped_column(Text, nullable=False, default="")
    line2: Mapped[str] = mapped_column(Text, nullable=False, default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    region: Mapped[str] = mapped_column(Text, nullable=False, default="")
    postal_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contact_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fax: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The old Warehouse page's plainer values (t_0086).
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class LotRow(Base):
    __tablename__ = "inventory_lots"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_alerted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class StockRow(Base):
    __tablename__ = "inventory_stock"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    lot_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    on_hand: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allocated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class SerialRow(Base):
    __tablename__ = "inventory_serials"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    serial: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    location_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    lot_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    transfer_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    asset_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class MovementRow(Base):
    """One change of stock. Only ever added."""

    __tablename__ = "inventory_movements"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    from_location_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    to_location_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    lot_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    serial_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    count_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    transfer_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="person")
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class AllocationRow(Base):
    __tablename__ = "inventory_allocations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    lot_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    serial_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class CountRow(Base):
    __tablename__ = "inventory_counts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    counted_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    counted_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class SettingsRow(Base):
    __tablename__ = "inventory_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    expiry_warning_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CounterRow(Base):
    __tablename__ = "inventory_counters"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    series: Mapped[str] = mapped_column(Text, primary_key=True)
    next_value: Mapped[int] = mapped_column(BigInteger, nullable=False)


class TransferRow(Base):
    __tablename__ = "inventory_transfers"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    from_location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    to_location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tracking: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    requested_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    shipped_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    shipped_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    received_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    cancelled_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assigned_to: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    route_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class TransferLineRow(Base):
    __tablename__ = "inventory_transfer_lines"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    transfer_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    lot_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    serials: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)


class ParLevelRow(Base):
    __tablename__ = "inventory_par_levels"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    item_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    minimum: Mapped[int] = mapped_column(Integer, nullable=False)
    maximum: Mapped[int] = mapped_column(Integer, nullable=False)
    alerted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ChangeRow(Base):
    """One change of an item, a location or a par level. Only ever added."""

    __tablename__ = "inventory_changes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    record_kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ServiceAreaRow(Base):
    """One ZIP (and city) a location serves, with its daily limit."""

    __tablename__ = "inventory_service_areas"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    location_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    postal_code: Mapped[str] = mapped_column(Text, nullable=False)
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    daily_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    # The state, the days of the week and the dates it is served (t_0086).
    region: Mapped[str] = mapped_column(Text, nullable=False, default="")
    weekdays: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), nullable=False, default=list)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)

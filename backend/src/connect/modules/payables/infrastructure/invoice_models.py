"""Invoice files, their pages, notes, adjustments, order links and invoice rules. They live
in the tenant's own database (t_0080). A file's content and every note are sealed: an
outside provider's invoice may name a patient.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class InvoiceFileRow(Base):
    __tablename__ = "payables_invoice_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_vendors.id"), nullable=True
    )
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class InvoiceContentRow(Base):
    __tablename__ = "payables_invoice_content"

    file_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("payables_invoice_files.id"), primary_key=True
    )
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class InvoicePageRow(Base):
    __tablename__ = "payables_invoice_pages"

    file_id: Mapped[UUID] = mapped_column(
        _ID, ForeignKey("payables_invoice_files.id"), primary_key=True
    )
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    bill_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_bills.id"), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class NoteRow(Base):
    __tablename__ = "payables_notes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    text_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AdjustmentRow(Base):
    __tablename__ = "payables_bill_adjustments"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    bill_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_bills.id"))
    line_id: Mapped[UUID | None] = mapped_column(
        _ID, ForeignKey("payables_bill_lines.id"), nullable=True
    )
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    note_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class OrderLinkRow(Base):
    __tablename__ = "payables_order_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    bill_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_bills.id"))
    bill_line_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("payables_bill_lines.id"))
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_item_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    order_number: Mapped[str] = mapped_column(Text, nullable=False, default="")
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class InvoiceRulesRow(Base):
    __tablename__ = "payables_invoice_rules"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    required: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    same_amount_check: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)

"""Documents tables. They live in the tenant's own database.

New in wave 1, step 7 (t_0024): `documents_files` took the file part of Intake's faxes,
`intake_fax_versions` became `documents_versions`, and `documents_links` is new. A document
keeps the record it belongs to as a type and an id, with no foreign key: no module's table
points into another's.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class DocumentRow(Base):
    """A document. Its title is plain business text; the bytes are in the object store."""

    __tablename__ = "documents_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    owner_type: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    received_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class DocumentVersionRow(Base):
    """One file of a document. A page edit adds a row; none is ever changed but for the
    mark that a redaction superseded it."""

    __tablename__ = "documents_versions"

    document_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    made_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    made_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    previous: Mapped[int | None] = mapped_column(Integer, nullable=True)
    restores: Mapped[int | None] = mapped_column(Integer, nullable=True)
    other_document_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Set when a later version is a redaction (t_0045); the one change a version gets.
    superseded_by_redaction: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class DocumentLinkRow(Base):
    __tablename__ = "documents_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    owner_type: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


# ---- managing documents (t_0079) --------------------------------------------------------


class DocumentSettingsRow(Base):
    """The organization's upload settings. One row, or none for the platform's limits."""

    __tablename__ = "documents_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    max_mb: Mapped[int] = mapped_column(Integer, nullable=False)
    content_types: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    max_files: Mapped[int] = mapped_column(Integer, nullable=False)
    notify_order_documents: Mapped[bool] = mapped_column(Boolean, nullable=False)
    bundle_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DocumentHistoryRow(Base):
    """A move or an email of a document. Only added."""

    __tablename__ = "documents_history"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_owner_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_owner_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    to_owner_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    to_owner_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    sent_to: Mapped[str] = mapped_column(Text, nullable=False, default="")


class DocumentBundleRow(Base):
    """A zip of many documents a person asked for, until it lapses."""

    __tablename__ = "documents_bundles"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")


class DocumentPageWordsRow(Base):
    """The search index of one page of a document's version in force: the words as a
    `tsvector` (the `simple` configuration, so names and numbers are kept as written).
    The page's text itself is not kept here."""

    __tablename__ = "documents_page_words"

    document_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    page: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    words: Mapped[str] = mapped_column(TSVECTOR, nullable=False)
    indexed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)

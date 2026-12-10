"""Messaging tables. They live in the tenant's own database.

Until wave 2, step 1 the templates were Intake's `intake_templates` and the messages
Intake's `intake_messages` (t_0027 renamed them). Intake never kept the words of a message,
so no sealed value was written before the move; the words and the address messaging seals
now are bound to "messaging_messages". Each message names its record as a type and an id,
and its contact by id, with no foreign key: no module's table points into another's.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ARRAY, Boolean, DateTime, Integer, LargeBinary, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class MessagingTemplateRow(Base):
    """A client's wording for one template of one module on one channel."""

    __tablename__ = "messaging_templates"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    owner: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    channel: Mapped[str] = mapped_column(Text, primary_key=True)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class MessagingMessageRow(Base):
    """One message, out or in. The address and the words are sealed; a keyed fingerprint
    of the address finds the contact a reply came from."""

    __tablename__ = "messaging_messages"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    record_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    record_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    address_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    address_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    body_sealed: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    module: Mapped[str] = mapped_column(Text, nullable=False)
    employee: Mapped[str] = mapped_column(Text, nullable=False, default="")
    template_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    template_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    not_before: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    provider_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    legacy_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    asks: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reply_until: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    answered_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    answer_of: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    routed_to: Mapped[str] = mapped_column(Text, nullable=False, default="")
    allowed_why: Mapped[str] = mapped_column(Text, nullable=False, default="")
    consent_purpose: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_voice: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class MessagingConversationMarkRow(Base):
    """A person's own mark on a texting conversation (t_0086): a contact's, or a number's
    by its keyed fingerprint only."""

    __tablename__ = "messaging_conversation_marks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    address_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    unread: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    favourite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class MessagingAttemptRow(Base):
    """One status a message took, in order."""

    __tablename__ = "messaging_attempts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    message_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    provider_ref: Mapped[str] = mapped_column(Text, nullable=False, default="")
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MessagingSettingsRow(Base):
    """The client's quiet hours."""

    __tablename__ = "messaging_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    quiet_start: Mapped[str] = mapped_column(Text, nullable=False)
    quiet_end: Mapped[str] = mapped_column(Text, nullable=False)
    keyword_replies: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MessagingBroadcastRow(Base):
    """A text to a chosen list of contacts, approved by a second person before it goes."""

    __tablename__ = "messaging_broadcasts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    contact_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    approved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    cancelled_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    cancel_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class MessagingDocumentLinkRow(Base):
    """A document sent by text as a signed, expiring link: to whom, by whom, opened how
    often, and whether it was taken back."""

    __tablename__ = "messaging_document_links"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    contact_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    revoked_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    opened: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_opened_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    shared_link_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MessagingMailboxRow(Base):
    """One of the organization's Microsoft 365 mailboxes in the app, and who may use it.
    No mail is kept: it stays in Microsoft 365."""

    __tablename__ = "messaging_mailboxes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    owner_user_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    member_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class MessagingMailboxActionRow(Base):
    """What a person did in a mailbox: which, who, what and when. Never a subject, an
    address or a body."""

    __tablename__ = "messaging_mailbox_actions"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    mailbox_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)

"""Team chat tables, in the tenant's own database (t_0083). A person is named by their user
id with no foreign key into identity's tables; an outside member by `chat_guests.id`."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, LargeBinary, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class ChatSettingsRow(Base):
    __tablename__ = "chat_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    notice_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ChatChannelRow(Base):
    __tablename__ = "chat_channels"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    private: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    record_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    record_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    audience: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ChatMemberRow(Base):
    __tablename__ = "chat_members"

    channel_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    who: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    joined_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    last_read_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    favourite: Mapped[bool] = mapped_column(Boolean, nullable=False)
    email_notice: Mapped[bool] = mapped_column(Boolean, nullable=False)
    link_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ChatGuestRow(Base):
    __tablename__ = "chat_guests"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="invited")


class ChatPostRow(Base):
    __tablename__ = "chat_posts"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    channel_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    author: Mapped[UUID] = mapped_column(_ID, nullable=False)
    author_kind: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    mentions: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False)
    everyone: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ChatNoticeRow(Base):
    __tablename__ = "chat_notices"

    post_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    who: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ChatNotificationRow(Base):
    __tablename__ = "chat_notifications"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


class ChatFileRow(Base):
    """A file shared with a message; the bytes are a document of `documents`."""

    __tablename__ = "chat_files"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    channel_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    post_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ChatPictureRow(Base):
    __tablename__ = "chat_pictures"

    channel_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    document_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID] = mapped_column(_ID, nullable=False)


class ChatPresenceRow(Base):
    __tablename__ = "chat_presence"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    who: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class ChatWebsiteRow(Base):
    __tablename__ = "chat_website"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    origins: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    answerer_ids: Mapped[list[UUID]] = mapped_column(ARRAY(_ID), nullable=False, default=list)
    greeting: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_check: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class ChatWebsiteCheckRow(Base):
    """A website visitor's code check. Only keyed hashes of the number and the code."""

    __tablename__ = "chat_website_checks"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    phone_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    code_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verified_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    channel_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)

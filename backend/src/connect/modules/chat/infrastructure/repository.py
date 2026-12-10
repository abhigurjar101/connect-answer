"""Team chat on the tenant's own database."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import array_agg
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.chat.domain.model import (
    DEFAULT_NOTICE_MINUTES,
    Channel,
    ChannelKind,
    ChatSettings,
    Guest,
    Member,
    MemberKind,
    Notification,
    Post,
    Role,
)
from connect.modules.chat.infrastructure.models import (
    ChatChannelRow,
    ChatGuestRow,
    ChatMemberRow,
    ChatNoticeRow,
    ChatNotificationRow,
    ChatPostRow,
    ChatSettingsRow,
)


def _channel(row: ChatChannelRow) -> Channel:
    return Channel(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=cast(ChannelKind, row.kind),
        name=row.name,
        topic=row.topic,
        private=row.private,
        created_at=row.created_at,
        created_by=row.created_by,
        archived_at=row.archived_at,
        record_type=row.record_type or "",
        record_id=row.record_id,
        audience="external" if row.audience == "external" else "team" if row.audience else None,
    )


def _member(row: ChatMemberRow) -> Member:
    return Member(
        channel_id=row.channel_id,
        who=row.who,
        kind=cast(MemberKind, row.kind),
        role=cast(Role, row.role),
        joined_at=row.joined_at,
        last_read_at=row.last_read_at,
        favourite=row.favourite,
        email_notice=row.email_notice,
        link_id=row.link_id,
    )


def _post(row: ChatPostRow) -> Post:
    return Post(
        id=row.id,
        tenant_id=row.tenant_id,
        channel_id=row.channel_id,
        author=row.author,
        author_kind=cast(MemberKind, row.author_kind),
        body=row.body,
        created_at=row.created_at,
        mentions=tuple(row.mentions or ()),
        everyone=row.everyone,
        edited_at=row.edited_at,
        deleted_at=row.deleted_at,
    )


def _guest(row: ChatGuestRow) -> Guest:
    return Guest(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        email=row.email,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def _notification(row: ChatNotificationRow) -> Notification:
    return Notification(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        kind=row.kind,
        title=row.title,
        link=row.link,
        created_at=row.created_at,
        read_at=row.read_at,
    )


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class SqlChatStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID) -> ChatSettings:
        row = await self._session.get(ChatSettingsRow, tenant_id)
        if row is None:
            return ChatSettings(tenant_id=tenant_id, notice_minutes=DEFAULT_NOTICE_MINUTES)
        return ChatSettings(
            tenant_id=row.tenant_id,
            notice_minutes=row.notice_minutes,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: ChatSettings) -> None:
        row = await self._session.get(ChatSettingsRow, settings.tenant_id)
        if row is None:
            row = ChatSettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.notice_minutes = settings.notice_minutes
        row.updated_at = settings.updated_at
        row.updated_by = settings.updated_by
        await self._session.flush()

    async def channel(self, tenant_id: UUID, channel_id: UUID) -> Channel | None:
        row = await self._session.get(ChatChannelRow, channel_id)
        return _channel(row) if row is not None and row.tenant_id == tenant_id else None

    async def channels_of(self, tenant_id: UUID, who: UUID) -> list[tuple[Channel, Member]]:
        rows = await self._session.execute(
            select(ChatChannelRow, ChatMemberRow)
            .join(ChatMemberRow, ChatMemberRow.channel_id == ChatChannelRow.id)
            .where(ChatChannelRow.tenant_id == tenant_id, ChatMemberRow.who == who)
        )
        return [(_channel(c), _member(m)) for c, m in rows.tuples()]

    async def open_channels(self, tenant_id: UUID) -> list[Channel]:
        rows = await self._session.scalars(
            select(ChatChannelRow)
            .where(
                ChatChannelRow.tenant_id == tenant_id,
                ChatChannelRow.kind == "channel",
                ChatChannelRow.private.is_(False),
                ChatChannelRow.archived_at.is_(None),
            )
            .order_by(ChatChannelRow.name)
        )
        return [_channel(row) for row in rows]

    async def about(self, tenant_id: UUID, record_type: str, record_id: UUID) -> list[Channel]:
        rows = await self._session.scalars(
            select(ChatChannelRow)
            .where(
                ChatChannelRow.tenant_id == tenant_id,
                ChatChannelRow.record_type == record_type,
                ChatChannelRow.record_id == record_id,
            )
            .order_by(ChatChannelRow.created_at)
        )
        return [_channel(row) for row in rows]

    async def name_taken(self, tenant_id: UUID, name: str, *, but: UUID | None) -> bool:
        query = select(ChatChannelRow.id).where(
            ChatChannelRow.tenant_id == tenant_id,
            ChatChannelRow.kind == "channel",
            func.lower(ChatChannelRow.name) == name.lower(),
        )
        if but is not None:
            query = query.where(ChatChannelRow.id != but)
        return (await self._session.scalar(query.limit(1))) is not None

    async def record_channel(
        self, tenant_id: UUID, record_type: str, record_id: UUID, audience: str
    ) -> Channel | None:
        row = await self._session.scalar(
            select(ChatChannelRow).where(
                ChatChannelRow.tenant_id == tenant_id,
                ChatChannelRow.record_type == record_type,
                ChatChannelRow.record_id == record_id,
                ChatChannelRow.audience == audience,
            )
        )
        return _channel(row) if row is not None else None

    async def direct_between(self, tenant_id: UUID, people: frozenset[UUID]) -> Channel | None:
        wanted = sorted(people)
        found = await self._session.scalar(
            select(ChatMemberRow.channel_id)
            .join(ChatChannelRow, ChatChannelRow.id == ChatMemberRow.channel_id)
            .where(ChatChannelRow.tenant_id == tenant_id, ChatChannelRow.kind == "direct")
            .group_by(ChatMemberRow.channel_id)
            .having(
                and_(
                    func.count() == len(wanted),
                    array_agg(ChatMemberRow.who).contains(wanted),
                )
            )
            .limit(1)
        )
        return await self.channel(tenant_id, found) if found is not None else None

    async def add_channel(self, channel: Channel) -> None:
        self._session.add(
            ChatChannelRow(
                id=channel.id,
                tenant_id=channel.tenant_id,
                kind=channel.kind,
                name=channel.name,
                topic=channel.topic,
                private=channel.private,
                created_at=channel.created_at,
                created_by=channel.created_by,
                archived_at=channel.archived_at,
                record_type=channel.record_type,
                record_id=channel.record_id,
                audience=channel.audience or "",
            )
        )
        await self._session.flush()

    async def save_channel(self, channel: Channel) -> None:
        row = await self._session.get(ChatChannelRow, channel.id)
        if row is None:
            return
        row.name = channel.name
        row.topic = channel.topic
        row.private = channel.private
        row.archived_at = channel.archived_at
        await self._session.flush()

    async def members(self, channel_id: UUID) -> list[Member]:
        rows = await self._session.scalars(
            select(ChatMemberRow).where(ChatMemberRow.channel_id == channel_id)
        )
        return [_member(row) for row in rows]

    async def member(self, channel_id: UUID, who: UUID) -> Member | None:
        row = await self._session.get(ChatMemberRow, (channel_id, who))
        return _member(row) if row is not None else None

    async def add_member(self, member: Member) -> None:
        channel = await self._session.get(ChatChannelRow, member.channel_id)
        if channel is None:
            return
        self._session.add(
            ChatMemberRow(
                channel_id=member.channel_id,
                who=member.who,
                tenant_id=channel.tenant_id,
                kind=member.kind,
                role=member.role,
                joined_at=member.joined_at,
                last_read_at=member.last_read_at,
                favourite=member.favourite,
                email_notice=member.email_notice,
                link_id=member.link_id,
            )
        )
        await self._session.flush()

    async def save_member(self, member: Member) -> None:
        row = await self._session.get(ChatMemberRow, (member.channel_id, member.who))
        if row is None:
            return
        row.role = member.role
        row.last_read_at = member.last_read_at
        row.favourite = member.favourite
        row.email_notice = member.email_notice
        row.link_id = member.link_id
        await self._session.flush()

    async def remove_member(self, channel_id: UUID, who: UUID) -> None:
        await self._session.execute(
            delete(ChatMemberRow).where(
                ChatMemberRow.channel_id == channel_id, ChatMemberRow.who == who
            )
        )

    async def add_post(self, post: Post) -> None:
        self._session.add(
            ChatPostRow(
                id=post.id,
                tenant_id=post.tenant_id,
                channel_id=post.channel_id,
                author=post.author,
                author_kind=post.author_kind,
                body=post.body,
                mentions=list(post.mentions),
                everyone=post.everyone,
                created_at=post.created_at,
                edited_at=post.edited_at,
                deleted_at=post.deleted_at,
            )
        )
        await self._session.flush()

    async def save_post(self, post: Post) -> None:
        row = await self._session.get(ChatPostRow, post.id)
        if row is None:
            return
        row.body = post.body
        row.edited_at = post.edited_at
        row.deleted_at = post.deleted_at
        await self._session.flush()

    async def post(self, tenant_id: UUID, post_id: UUID) -> Post | None:
        row = await self._session.get(ChatPostRow, post_id)
        return _post(row) if row is not None and row.tenant_id == tenant_id else None

    async def posts(self, channel_id: UUID, *, before: datetime | None, limit: int) -> list[Post]:
        query = select(ChatPostRow).where(ChatPostRow.channel_id == channel_id)
        if before is not None:
            query = query.where(ChatPostRow.created_at < before)
        rows = await self._session.scalars(
            query.order_by(ChatPostRow.created_at.desc(), ChatPostRow.id.desc()).limit(limit)
        )
        return [_post(row) for row in rows]

    async def last_posts(self, channel_ids: Sequence[UUID]) -> Mapping[UUID, datetime]:
        if not channel_ids:
            return {}
        rows = await self._session.execute(
            select(ChatPostRow.channel_id, func.max(ChatPostRow.created_at))
            .where(ChatPostRow.channel_id.in_(channel_ids))
            .group_by(ChatPostRow.channel_id)
        )
        return {channel_id: at for channel_id, at in rows.tuples()}

    async def unread_counts(
        self, tenant_id: UUID, who: UUID, channel_ids: Sequence[UUID]
    ) -> Mapping[UUID, int]:
        if not channel_ids:
            return {}
        rows = await self._session.execute(
            select(ChatPostRow.channel_id, func.count())
            .join(
                ChatMemberRow,
                and_(ChatMemberRow.channel_id == ChatPostRow.channel_id, ChatMemberRow.who == who),
            )
            .where(
                ChatPostRow.tenant_id == tenant_id,
                ChatPostRow.channel_id.in_(channel_ids),
                ChatPostRow.author != who,
                ChatPostRow.deleted_at.is_(None),
                or_(
                    ChatMemberRow.last_read_at.is_(None),
                    ChatPostRow.created_at > ChatMemberRow.last_read_at,
                ),
            )
            .group_by(ChatPostRow.channel_id)
        )
        return {channel_id: int(count) for channel_id, count in rows.tuples()}

    async def search(
        self, tenant_id: UUID, channel_ids: Sequence[UUID], text: str, *, limit: int
    ) -> list[Post]:
        if not channel_ids:
            return []
        rows = await self._session.scalars(
            select(ChatPostRow)
            .where(
                ChatPostRow.tenant_id == tenant_id,
                ChatPostRow.channel_id.in_(channel_ids),
                ChatPostRow.deleted_at.is_(None),
                ChatPostRow.body.ilike(_like(text), escape="\\"),
            )
            .order_by(ChatPostRow.created_at.desc())
            .limit(limit)
        )
        return [_post(row) for row in rows]

    async def recent_posts(
        self, tenant_id: UUID, *, since: datetime, until: datetime
    ) -> list[Post]:
        direct = select(ChatChannelRow.id).where(
            ChatChannelRow.tenant_id == tenant_id, ChatChannelRow.kind == "direct"
        )
        rows = await self._session.scalars(
            select(ChatPostRow)
            .where(
                ChatPostRow.tenant_id == tenant_id,
                ChatPostRow.created_at >= since,
                ChatPostRow.created_at <= until,
                ChatPostRow.deleted_at.is_(None),
                or_(
                    ChatPostRow.everyone.is_(True),
                    func.cardinality(ChatPostRow.mentions) > 0,
                    ChatPostRow.channel_id.in_(direct),
                ),
            )
            .order_by(ChatPostRow.created_at)
            .limit(2000)
        )
        return [_post(row) for row in rows]

    async def noticed(self, post_id: UUID) -> frozenset[UUID]:
        rows = await self._session.scalars(
            select(ChatNoticeRow.who).where(ChatNoticeRow.post_id == post_id)
        )
        return frozenset(rows)

    async def add_notice(self, tenant_id: UUID, post_id: UUID, who: UUID, at: datetime) -> None:
        self._session.add(ChatNoticeRow(post_id=post_id, who=who, tenant_id=tenant_id, sent_at=at))
        await self._session.flush()

    async def guest(self, tenant_id: UUID, guest_id: UUID) -> Guest | None:
        row = await self._session.get(ChatGuestRow, guest_id)
        return _guest(row) if row is not None and row.tenant_id == tenant_id else None

    async def guest_by_email(self, tenant_id: UUID, email: str) -> Guest | None:
        row = await self._session.scalar(
            select(ChatGuestRow).where(
                ChatGuestRow.tenant_id == tenant_id, ChatGuestRow.email == email
            )
        )
        return _guest(row) if row is not None else None

    async def add_guest(self, guest: Guest) -> None:
        self._session.add(
            ChatGuestRow(
                id=guest.id,
                tenant_id=guest.tenant_id,
                name=guest.name,
                email=guest.email,
                created_at=guest.created_at,
                created_by=guest.created_by,
            )
        )
        await self._session.flush()

    async def guests(self, ids: Sequence[UUID]) -> Mapping[UUID, Guest]:
        if not ids:
            return {}
        rows = await self._session.scalars(select(ChatGuestRow).where(ChatGuestRow.id.in_(ids)))
        return {row.id: _guest(row) for row in rows}

    async def guest_channels(self, guest_id: UUID) -> list[UUID]:
        rows = await self._session.scalars(
            select(ChatMemberRow.channel_id).where(ChatMemberRow.who == guest_id)
        )
        return list(rows)

    async def add_notification(self, notification: Notification) -> None:
        self._session.add(
            ChatNotificationRow(
                id=notification.id,
                tenant_id=notification.tenant_id,
                user_id=notification.user_id,
                kind=notification.kind,
                title=notification.title,
                link=notification.link,
                created_at=notification.created_at,
                read_at=notification.read_at,
            )
        )
        await self._session.flush()

    async def notifications(
        self, tenant_id: UUID, user_id: UUID, *, unread_only: bool, limit: int
    ) -> list[Notification]:
        query = select(ChatNotificationRow).where(
            ChatNotificationRow.tenant_id == tenant_id, ChatNotificationRow.user_id == user_id
        )
        if unread_only:
            query = query.where(ChatNotificationRow.read_at.is_(None))
        rows = await self._session.scalars(
            query.order_by(ChatNotificationRow.created_at.desc()).limit(limit)
        )
        return [_notification(row) for row in rows]

    async def unread_notifications(self, tenant_id: UUID, user_id: UUID) -> int:
        found = await self._session.scalar(
            select(func.count()).where(
                ChatNotificationRow.tenant_id == tenant_id,
                ChatNotificationRow.user_id == user_id,
                ChatNotificationRow.read_at.is_(None),
            )
        )
        return int(found or 0)

    async def read_notifications(
        self, tenant_id: UUID, user_id: UUID, ids: Sequence[UUID] | None, at: datetime
    ) -> int:
        query = (
            update(ChatNotificationRow)
            .where(
                ChatNotificationRow.tenant_id == tenant_id,
                ChatNotificationRow.user_id == user_id,
                ChatNotificationRow.read_at.is_(None),
            )
            .values(read_at=at)
        )
        if ids is not None:
            query = query.where(ChatNotificationRow.id.in_(list(ids)))
        result = await self._session.execute(query)
        return int(getattr(result, "rowcount", 0) or 0)

    async def delete_notification(
        self, tenant_id: UUID, user_id: UUID, notification_id: UUID
    ) -> bool:
        result = await self._session.execute(
            delete(ChatNotificationRow).where(
                ChatNotificationRow.id == notification_id,
                ChatNotificationRow.tenant_id == tenant_id,
                ChatNotificationRow.user_id == user_id,
            )
        )
        return bool(getattr(result, "rowcount", 0))

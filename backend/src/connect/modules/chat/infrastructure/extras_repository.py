"""Team chat's files, pictures, who is online and the website widget, on the tenant's own
database."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.chat.domain.extras import ChatFile, WebsiteCheck, WebsiteSettings
from connect.modules.chat.infrastructure.models import (
    ChatFileRow,
    ChatGuestRow,
    ChatPictureRow,
    ChatPresenceRow,
    ChatWebsiteCheckRow,
    ChatWebsiteRow,
)


def _file(row: ChatFileRow) -> ChatFile:
    return ChatFile(
        id=row.id,
        tenant_id=row.tenant_id,
        channel_id=row.channel_id,
        post_id=row.post_id,
        document_id=row.document_id,
        name=row.name,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        created_at=row.created_at,
    )


def _check(row: ChatWebsiteCheckRow) -> WebsiteCheck:
    return WebsiteCheck(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        email=row.email,
        phone_hash=bytes(row.phone_hash),
        code_hash=bytes(row.code_hash),
        origin=row.origin,
        created_at=row.created_at,
        expires_at=row.expires_at,
        attempts=row.attempts,
        verified_at=row.verified_at,
        channel_id=row.channel_id,
    )


class SqlChatExtrasStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- files ----------------------------------------------------------------------------

    async def add_file(self, file: ChatFile) -> None:
        self._session.add(
            ChatFileRow(
                id=file.id,
                tenant_id=file.tenant_id,
                channel_id=file.channel_id,
                post_id=file.post_id,
                document_id=file.document_id,
                name=file.name,
                content_type=file.content_type,
                size_bytes=file.size_bytes,
                created_at=file.created_at,
            )
        )
        await self._session.flush()

    async def file(self, tenant_id: UUID, file_id: UUID) -> ChatFile | None:
        row = await self._session.scalar(
            select(ChatFileRow).where(ChatFileRow.tenant_id == tenant_id, ChatFileRow.id == file_id)
        )
        return _file(row) if row is not None else None

    async def files_of(self, post_ids: Sequence[UUID]) -> Mapping[UUID, list[ChatFile]]:
        rows = await self._session.scalars(
            select(ChatFileRow)
            .where(ChatFileRow.post_id.in_(list(post_ids)))
            .order_by(ChatFileRow.created_at, ChatFileRow.name)
        )
        found: dict[UUID, list[ChatFile]] = {}
        for row in rows:
            found.setdefault(row.post_id, []).append(_file(row))
        return found

    # -- pictures -------------------------------------------------------------------------

    async def picture(self, channel_id: UUID) -> UUID | None:
        return await self._session.scalar(
            select(ChatPictureRow.document_id).where(ChatPictureRow.channel_id == channel_id)
        )

    async def pictures(self, channel_ids: Sequence[UUID]) -> frozenset[UUID]:
        rows = await self._session.scalars(
            select(ChatPictureRow.channel_id).where(
                ChatPictureRow.channel_id.in_(list(channel_ids))
            )
        )
        return frozenset(rows)

    async def set_picture(
        self, tenant_id: UUID, channel_id: UUID, document_id: UUID | None, by: UUID, at: datetime
    ) -> None:
        if document_id is None:
            await self._session.execute(
                delete(ChatPictureRow).where(ChatPictureRow.channel_id == channel_id)
            )
            return
        statement = insert(ChatPictureRow).values(
            channel_id=channel_id,
            tenant_id=tenant_id,
            document_id=document_id,
            updated_at=at,
            updated_by=by,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[ChatPictureRow.channel_id],
                set_={
                    "document_id": statement.excluded.document_id,
                    "updated_at": statement.excluded.updated_at,
                    "updated_by": statement.excluded.updated_by,
                },
            )
        )

    # -- online now -----------------------------------------------------------------------

    async def seen(self, tenant_id: UUID, who: UUID, at: datetime) -> None:
        statement = insert(ChatPresenceRow).values(tenant_id=tenant_id, who=who, seen_at=at)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[ChatPresenceRow.tenant_id, ChatPresenceRow.who],
                set_={"seen_at": statement.excluded.seen_at},
            )
        )

    async def online(self, tenant_id: UUID, since: datetime) -> frozenset[UUID]:
        rows = await self._session.scalars(
            select(ChatPresenceRow.who).where(
                ChatPresenceRow.tenant_id == tenant_id, ChatPresenceRow.seen_at >= since
            )
        )
        return frozenset(rows)

    # -- the website widget ---------------------------------------------------------------

    async def website(self, tenant_id: UUID) -> WebsiteSettings:
        row = await self._session.get(ChatWebsiteRow, tenant_id)
        if row is None:
            return WebsiteSettings(tenant_id=tenant_id)
        return WebsiteSettings(
            tenant_id=tenant_id,
            enabled=row.enabled,
            origins=tuple(row.origins or ()),
            answerer_ids=frozenset(row.answerer_ids or ()),
            greeting=row.greeting,
            text_check=row.text_check,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_website(self, settings: WebsiteSettings) -> None:
        values = {
            "enabled": settings.enabled,
            "origins": list(settings.origins),
            "answerer_ids": sorted(settings.answerer_ids, key=str),
            "greeting": settings.greeting,
            "text_check": settings.text_check,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        statement = insert(ChatWebsiteRow).values(tenant_id=settings.tenant_id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[ChatWebsiteRow.tenant_id],
                set_={key: statement.excluded[key] for key in values},
            )
        )

    async def add_check(self, check: WebsiteCheck) -> None:
        self._session.add(
            ChatWebsiteCheckRow(
                id=check.id,
                tenant_id=check.tenant_id,
                name=check.name,
                email=check.email,
                phone_hash=check.phone_hash,
                code_hash=check.code_hash,
                origin=check.origin,
                created_at=check.created_at,
                expires_at=check.expires_at,
                attempts=check.attempts,
                verified_at=check.verified_at,
                channel_id=check.channel_id,
            )
        )
        await self._session.flush()

    async def check(self, tenant_id: UUID, check_id: UUID) -> WebsiteCheck | None:
        row = await self._session.scalar(
            select(ChatWebsiteCheckRow).where(
                ChatWebsiteCheckRow.tenant_id == tenant_id, ChatWebsiteCheckRow.id == check_id
            )
        )
        return _check(row) if row is not None else None

    async def save_check(self, check: WebsiteCheck) -> None:
        await self._session.execute(
            update(ChatWebsiteCheckRow)
            .where(ChatWebsiteCheckRow.id == check.id)
            .values(
                attempts=check.attempts,
                verified_at=check.verified_at,
                channel_id=check.channel_id,
            )
        )

    async def checks_since(self, tenant_id: UUID, phone_hash: bytes, since: datetime) -> int:
        found = await self._session.scalar(
            select(func.count())
            .select_from(ChatWebsiteCheckRow)
            .where(
                ChatWebsiteCheckRow.tenant_id == tenant_id,
                ChatWebsiteCheckRow.phone_hash == phone_hash,
                ChatWebsiteCheckRow.created_at >= since,
            )
        )
        return int(found or 0)

    async def mark_website_guest(self, guest_id: UUID) -> None:
        await self._session.execute(
            update(ChatGuestRow).where(ChatGuestRow.id == guest_id).values(source="website")
        )

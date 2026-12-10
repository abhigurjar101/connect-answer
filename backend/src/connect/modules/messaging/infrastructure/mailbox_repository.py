"""The organization's mailboxes in the app and what was done in them, in the tenant's
database."""

from __future__ import annotations

from datetime import datetime
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.messaging.domain.mailboxes import MailAction, Mailbox, MailboxKind
from connect.modules.messaging.infrastructure.models import (
    MessagingMailboxActionRow,
    MessagingMailboxRow,
)


def _mailbox(row: MessagingMailboxRow) -> Mailbox:
    return Mailbox(
        id=row.id,
        tenant_id=row.tenant_id,
        address=row.address,
        display_name=row.display_name,
        kind=cast(MailboxKind, row.kind),
        owner_user_id=row.owner_user_id,
        member_ids=frozenset(row.member_ids or ()),
        enabled=row.enabled,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
    )


class SqlMailboxStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def mailboxes(self, tenant_id: UUID) -> list[Mailbox]:
        rows = await self._session.scalars(
            select(MessagingMailboxRow)
            .where(MessagingMailboxRow.tenant_id == tenant_id)
            .order_by(MessagingMailboxRow.kind, func.lower(MessagingMailboxRow.display_name))
        )
        return [_mailbox(row) for row in rows]

    async def mailbox(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None:
        row = await self._session.scalar(
            select(MessagingMailboxRow).where(
                MessagingMailboxRow.tenant_id == tenant_id, MessagingMailboxRow.id == mailbox_id
            )
        )
        return _mailbox(row) if row is not None else None

    async def by_address(self, tenant_id: UUID, address: str) -> Mailbox | None:
        row = await self._session.scalar(
            select(MessagingMailboxRow).where(
                MessagingMailboxRow.tenant_id == tenant_id,
                MessagingMailboxRow.address == address.strip().lower(),
            )
        )
        return _mailbox(row) if row is not None else None

    async def save(self, mailbox: Mailbox) -> None:
        assert mailbox.created_at is not None and mailbox.created_by is not None
        statement = insert(MessagingMailboxRow).values(
            id=mailbox.id,
            tenant_id=mailbox.tenant_id,
            address=mailbox.address,
            display_name=mailbox.display_name,
            kind=mailbox.kind,
            owner_user_id=mailbox.owner_user_id,
            member_ids=sorted(mailbox.member_ids, key=str),
            enabled=mailbox.enabled,
            created_at=mailbox.created_at,
            created_by=mailbox.created_by,
            updated_at=mailbox.updated_at or mailbox.created_at,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[MessagingMailboxRow.id],
                set_={
                    "display_name": statement.excluded.display_name,
                    "owner_user_id": statement.excluded.owner_user_id,
                    "member_ids": statement.excluded.member_ids,
                    "enabled": statement.excluded.enabled,
                    "updated_at": statement.excluded.updated_at,
                },
            )
        )

    async def record(
        self, tenant_id: UUID, mailbox_id: UUID, user_id: UUID, action: MailAction, at: datetime
    ) -> None:
        self._session.add(
            MessagingMailboxActionRow(
                id=uuid4(),
                tenant_id=tenant_id,
                mailbox_id=mailbox_id,
                user_id=user_id,
                action=action,
                at=at,
            )
        )
        await self._session.flush()

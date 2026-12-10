"""The organization's mailboxes in its own database (t_0082). No secret is kept here: the
mail app's credentials are the platform's, in the secret store."""

from __future__ import annotations

import builtins
from datetime import datetime
from uuid import UUID

from sqlalchemy import ARRAY, Boolean, DateTime, Text, Uuid, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.integrations.domain.mailboxes import Mailbox, purpose_of, state_of
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class MailboxRow(Base):
    __tablename__ = "integrations_mailboxes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    folder: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checked_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    check_state: Mapped[str] = mapped_column(Text, nullable=False, default="never")
    check_problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    folders: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    switched_on_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    read_through: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _mailbox(row: MailboxRow) -> Mailbox:
    return Mailbox(
        id=row.id,
        tenant_id=row.tenant_id,
        purpose=purpose_of(row.purpose),
        address=row.address,
        folder=row.folder,
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
        checked_at=row.checked_at,
        check_state=state_of(row.check_state),
        check_problem=row.check_problem,
        folders=tuple(row.folders or ()),
        switched_on_at=row.switched_on_at,
        read_through=row.read_through,
    )


class SqlMailboxStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> builtins.list[Mailbox]:
        rows = await self._session.scalars(
            select(MailboxRow)
            .where(MailboxRow.tenant_id == tenant_id)
            .order_by(MailboxRow.purpose, MailboxRow.address)
            .execution_options(populate_existing=True)
        )
        return [_mailbox(row) for row in rows]

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> Mailbox | None:
        row = await self._session.scalar(
            select(MailboxRow)
            .where(MailboxRow.tenant_id == tenant_id, MailboxRow.id == mailbox_id)
            .execution_options(populate_existing=True)
        )
        return _mailbox(row) if row is not None else None

    async def save(self, mailbox: Mailbox) -> None:
        values = {
            "folder": mailbox.folder,
            "enabled": mailbox.enabled,
            "checked_at": mailbox.checked_at,
            "check_state": mailbox.check_state,
            "check_problem": mailbox.check_problem,
            "folders": list(mailbox.folders),
            "switched_on_at": mailbox.switched_on_at,
            "read_through": mailbox.read_through,
            "updated_at": mailbox.updated_at,
            "updated_by": mailbox.updated_by,
        }
        await self._session.execute(
            insert(MailboxRow)
            .values(
                id=mailbox.id,
                tenant_id=mailbox.tenant_id,
                purpose=mailbox.purpose,
                address=mailbox.address,
                created_at=mailbox.created_at,
                created_by=mailbox.created_by,
                **values,
            )
            .on_conflict_do_update(index_elements=[MailboxRow.id], set_=values)
        )

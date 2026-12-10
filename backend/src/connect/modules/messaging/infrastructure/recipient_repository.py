"""The recipient check's switch and the recipients a person confirmed (t_0108).

A confirmed recipient is kept only as the keyed fingerprint of its address (digits of a
number, a lower-case email, a place id), under the organization's data key: the address is
never stored here.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, LargeBinary, Text, Uuid, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.messaging.domain.recipients import RecipientSwitch
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class MessagingRecipientSettingsRow(Base):
    __tablename__ = "messaging_recipient_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    check_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class MessagingConfirmedRecipientRow(Base):
    __tablename__ = "messaging_confirmed_recipients"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    address_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    confirmed_by: Mapped[UUID] = mapped_column(_ID, nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


def _purpose(channel: str) -> bytes:
    return b"messaging.recipient." + channel.encode("ascii")


class SqlRecipientStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def recipient_switch(self, tenant_id: UUID) -> RecipientSwitch | None:
        row = await self._session.get(
            MessagingRecipientSettingsRow, tenant_id, populate_existing=True
        )
        if row is None:
            return None
        return RecipientSwitch(
            tenant_id=row.tenant_id,
            on=row.check_on,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_recipient_switch(self, switch: RecipientSwitch) -> None:
        assert switch.updated_at is not None
        values = {
            "tenant_id": switch.tenant_id,
            "check_on": switch.on,
            "updated_at": switch.updated_at,
            "updated_by": switch.updated_by,
        }
        statement = insert(MessagingRecipientSettingsRow).values(**values)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[MessagingRecipientSettingsRow.tenant_id],
                set_={k: v for k, v in values.items() if k != "tenant_id"},
            )
        )

    async def recipient_confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        if not address:
            return False
        cipher = await field_cipher(self._session)
        found = await self._session.scalar(
            select(MessagingConfirmedRecipientRow.id)
            .where(
                MessagingConfirmedRecipientRow.tenant_id == tenant_id,
                MessagingConfirmedRecipientRow.channel == channel,
                MessagingConfirmedRecipientRow.address_hash.in_(
                    cipher.lookups(address, _purpose(channel))
                ),
            )
            .limit(1)
        )
        return found is not None

    async def confirm_recipient(
        self, tenant_id: UUID, channel: str, address: str, *, by: UUID, at: datetime, note: str
    ) -> None:
        if await self.recipient_confirmed(tenant_id, channel, address):
            return
        cipher = await field_cipher(self._session)
        await self._session.execute(
            insert(MessagingConfirmedRecipientRow)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                channel=channel,
                address_hash=cipher.lookup(address, _purpose(channel)),
                confirmed_by=by,
                confirmed_at=at,
                note=note,
            )
            .on_conflict_do_nothing()
        )

"""The organization's extra mailboxes (t_0066): `MailboxDirectory`, and one mailbox's
sign-in as a `MailboxStore`, kept the same way as the first mailbox's
(`SqlMailboxStore`): the client id, client secret and refresh token sealed with the
organization's field key, bound to the row they are stored in."""

from __future__ import annotations

import base64
import builtins
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.outreach.application.ports import MailboxStore, StoredMailbox
from connect.modules.outreach.domain.mailbox import (
    ExtraMailbox,
    MailboxState,
    MailboxType,
    Provider,
)
from connect.modules.outreach.infrastructure.models import SalesExtraMailboxRow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_SEALED = "fk1:"
_FIELDS = ("client_id", "client_secret_sealed", "refresh_token_sealed")
# A row whose provider is not chosen yet.
NEW = "new"

_NO_CONNECTION: dict[str, object] = {
    "client_id": "",
    "client_secret_sealed": "",
    "refresh_token_sealed": "",
    "address": "",
    "state": NEW,
    "pending_hash": "",
    "pending_expires": None,
    "connected_at": None,
    "can_read": False,
    "replies_checked_at": None,
    "provider": "google",
    "mailbox_type": "own",
    "connected_user": "",
    "personal": False,
    "wants_read": True,
}


def _details(row: SalesExtraMailboxRow) -> ExtraMailbox:
    return ExtraMailbox(
        id=row.id,
        tenant_id=row.tenant_id,
        label=row.label,
        from_name=row.from_name,
        signature=row.signature,
        daily_cap=row.daily_cap,
        created_at=row.created_at,
    )


class SqlExtraMailboxStore:
    """One extra mailbox's sign-in. Every query names both the organization and the
    mailbox, so one organization can never reach another's mailbox."""

    def __init__(self, session: AsyncSession, mailbox_id: UUID) -> None:
        self._session = session
        self._id = mailbox_id

    def _place(self, column: str) -> bytes:
        return place("sales_extra_mailboxes", column, self._id)

    async def _seal(self, column: str, value: str) -> str:
        if not value:
            return ""
        cipher = await field_cipher(self._session)
        return _SEALED + base64.b64encode(cipher.seal(value, self._place(column))).decode("ascii")

    async def _open(self, column: str, stored: str) -> str:
        if not stored.startswith(_SEALED):
            return stored
        cipher = await field_cipher(self._session)
        return cipher.open(base64.b64decode(stored[len(_SEALED) :]), self._place(column))

    async def _row(self, tenant_id: UUID) -> SalesExtraMailboxRow | None:
        return await self._session.scalar(
            select(SalesExtraMailboxRow)
            .where(SalesExtraMailboxRow.tenant_id == tenant_id, SalesExtraMailboxRow.id == self._id)
            .execution_options(populate_existing=True)
        )

    async def get(self, tenant_id: UUID) -> StoredMailbox | None:
        row = await self._row(tenant_id)
        if row is None or row.state == NEW:
            return None
        opened = {
            column: await self._open(column, cast(str, getattr(row, column))) for column in _FIELDS
        }
        return StoredMailbox(
            tenant_id=row.tenant_id,
            client_id=opened["client_id"],
            client_secret_sealed=opened["client_secret_sealed"],
            refresh_token_sealed=opened["refresh_token_sealed"],
            address=row.address,
            state=cast(MailboxState, row.state),
            pending_hash=row.pending_hash,
            pending_expires=row.pending_expires,
            connected_at=row.connected_at,
            can_read=row.can_read,
            replies_checked_at=row.replies_checked_at,
            provider=cast(Provider, row.provider),
            mailbox_type=cast(MailboxType, row.mailbox_type),
            connected_user=row.connected_user,
            personal=row.personal,
            wants_read=row.wants_read,
            mailbox_id=row.id,
            label=row.label,
            from_name=row.from_name,
            signature=row.signature,
            daily_cap=row.daily_cap,
        )

    async def _update(self, tenant_id: UUID, **values: object) -> None:
        await self._session.execute(
            update(SalesExtraMailboxRow)
            .where(SalesExtraMailboxRow.tenant_id == tenant_id, SalesExtraMailboxRow.id == self._id)
            .values(**values)
        )

    async def save_app(
        self, tenant_id: UUID, *, client_id: str, client_secret_sealed: str, now: datetime
    ) -> None:
        await self._update(
            tenant_id,
            **{
                **_NO_CONNECTION,
                "client_id": await self._seal("client_id", client_id),
                "client_secret_sealed": await self._seal(
                    "client_secret_sealed", client_secret_sealed
                ),
                "state": "app_saved",
                "updated_at": now,
            },
        )

    async def begin_connect(
        self, tenant_id: UUID, *, pending_hash: str, expires: datetime, now: datetime
    ) -> None:
        await self._update(
            tenant_id, pending_hash=pending_hash, pending_expires=expires, updated_at=now
        )

    async def clear_pending(self, tenant_id: UUID) -> None:
        await self._update(tenant_id, pending_hash="", pending_expires=None)

    async def begin_microsoft(
        self,
        tenant_id: UUID,
        *,
        mailbox_type: MailboxType,
        address: str,
        wants_read: bool,
        pending_hash: str,
        expires: datetime,
        now: datetime,
    ) -> None:
        pending = {
            "pending_hash": pending_hash,
            "pending_expires": expires,
            "wants_read": wants_read,
            "updated_at": now,
        }
        current = await self.get(tenant_id)
        if current is not None and current.provider == "microsoft":
            await self._update(
                tenant_id, mailbox_type=mailbox_type, address=address or current.address, **pending
            )
            return
        await self._update(
            tenant_id,
            **{
                **_NO_CONNECTION,
                "provider": "microsoft",
                "address": address,
                "mailbox_type": mailbox_type,
                "state": "app_saved",
                **pending,
            },
        )

    async def complete_connect(
        self,
        tenant_id: UUID,
        *,
        refresh_token_sealed: str,
        address: str,
        can_read: bool,
        now: datetime,
        connected_user: str = "",
        personal: bool = False,
        state: MailboxState = "connected",
    ) -> None:
        await self._update(
            tenant_id,
            refresh_token_sealed=await self._seal("refresh_token_sealed", refresh_token_sealed),
            address=address,
            can_read=can_read,
            replies_checked_at=None,
            state=state,
            connected_user=connected_user,
            personal=personal,
            pending_hash="",
            pending_expires=None,
            connected_at=now,
            updated_at=now,
        )

    async def save_refresh(self, tenant_id: UUID, refresh_token_sealed: str) -> None:
        await self._update(
            tenant_id,
            refresh_token_sealed=await self._seal("refresh_token_sealed", refresh_token_sealed),
        )

    async def set_state(self, tenant_id: UUID, state: MailboxState, *, now: datetime) -> None:
        await self._update(tenant_id, state=state, updated_at=now)

    async def set_can_read(self, tenant_id: UUID, value: bool, *, now: datetime) -> None:
        await self._update(tenant_id, can_read=value, updated_at=now)

    async def set_replies_checked(self, tenant_id: UUID, at: datetime) -> None:
        await self._update(tenant_id, replies_checked_at=at)

    async def readable_tenants(self) -> list[UUID]:
        rows = await self._session.scalars(
            select(SalesExtraMailboxRow.tenant_id).where(
                SalesExtraMailboxRow.id == self._id,
                SalesExtraMailboxRow.state == "connected",
                SalesExtraMailboxRow.can_read.is_(True),
            )
        )
        return list(rows)

    async def mark_needs_reconnect(self, tenant_id: UUID, *, now: datetime) -> None:
        await self._update(tenant_id, state="needs_reconnect", updated_at=now)

    async def delete(self, tenant_id: UUID) -> None:
        """Forget the sign-in; the mailbox's name and sending details stay."""
        await self._update(tenant_id, **_NO_CONNECTION)


class SqlMailboxDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> builtins.list[ExtraMailbox]:
        rows = await self._session.scalars(
            select(SalesExtraMailboxRow)
            .where(SalesExtraMailboxRow.tenant_id == tenant_id)
            .order_by(SalesExtraMailboxRow.created_at, SalesExtraMailboxRow.id)
        )
        return [_details(row) for row in rows]

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> ExtraMailbox | None:
        row = await self._session.scalar(
            select(SalesExtraMailboxRow).where(
                SalesExtraMailboxRow.tenant_id == tenant_id, SalesExtraMailboxRow.id == mailbox_id
            )
        )
        return None if row is None else _details(row)

    async def add(self, mailbox: ExtraMailbox) -> None:
        self._session.add(
            SalesExtraMailboxRow(
                id=mailbox.id,
                tenant_id=mailbox.tenant_id,
                label=mailbox.label,
                from_name=mailbox.from_name,
                signature=mailbox.signature,
                daily_cap=mailbox.daily_cap,
                created_at=mailbox.created_at,
                updated_at=mailbox.created_at,
                **_NO_CONNECTION,
            )
        )
        await self._session.flush()

    async def update(
        self,
        tenant_id: UUID,
        mailbox_id: UUID,
        *,
        label: str,
        from_name: str,
        signature: str,
        daily_cap: int,
        now: datetime,
    ) -> None:
        await self._session.execute(
            update(SalesExtraMailboxRow)
            .where(
                SalesExtraMailboxRow.tenant_id == tenant_id, SalesExtraMailboxRow.id == mailbox_id
            )
            .values(
                label=label,
                from_name=from_name,
                signature=signature,
                daily_cap=daily_cap,
                updated_at=now,
            )
        )

    async def remove(self, tenant_id: UUID, mailbox_id: UUID) -> None:
        await self._session.execute(
            delete(SalesExtraMailboxRow).where(
                SalesExtraMailboxRow.tenant_id == tenant_id, SalesExtraMailboxRow.id == mailbox_id
            )
        )

    def store(self, mailbox_id: UUID) -> MailboxStore:
        return SqlExtraMailboxStore(self._session, mailbox_id)

    async def readable(self, tenant_id: UUID) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(SalesExtraMailboxRow.id).where(
                SalesExtraMailboxRow.tenant_id == tenant_id,
                SalesExtraMailboxRow.state == "connected",
                SalesExtraMailboxRow.can_read.is_(True),
            )
        )
        return list(rows)

    async def any_readable(self) -> builtins.list[UUID]:
        """Organizations (in this database) with an extra mailbox that may be read."""
        rows = await self._session.scalars(
            select(SalesExtraMailboxRow.tenant_id)
            .where(
                SalesExtraMailboxRow.state == "connected", SalesExtraMailboxRow.can_read.is_(True)
            )
            .distinct()
        )
        return list(rows)

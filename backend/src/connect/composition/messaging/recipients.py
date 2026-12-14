"""The recipient check before patient data leaves (C0249), wired to every outbound channel.

`messaging` keeps the check (`application/recipients.py`): its switch, off for every
organization, and the recipients a person confirmed. Here it is told what the other modules
know: the directory's fax numbers, emails and places (`directory`), a contact's addresses on
file (`contacts`), and where a send that waits raises its "Needs you" item (`workqueue`). The
preview reads messaging's own sends, documents emailed (`documents`) and orders shared on the
portal (`portal`). Each channel asks through its own port:

- messaging (texts and emails to contacts): `MessagingService(recipients=...)`,
- documents (a file emailed): `DocumentRecipients`,
- Intake (a doctor fax): `IntakeRecipients`, on top of its own fax number floor,
- the portal (an order shared with a facility or lab): `PortalRecipients`.

This file imports no other host but `workqueue`, so `messaging` and `documents` may import it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.directory.infrastructure.models import DirectoryPersonRow, DirectoryPlaceRow
from connect.modules.documents.domain.documents import Document
from connect.modules.documents.infrastructure.models import DocumentHistoryRow
from connect.modules.messaging.application.recipients import (
    MessagesSent,
    RecentSends,
    RecipientGate,
    SendFacts,
)
from connect.modules.messaging.domain.messages import Reach
from connect.modules.messaging.domain.recipients import SentRecipient, recipient_address
from connect.modules.messaging.infrastructure.recipient_repository import SqlRecipientStore
from connect.modules.messaging.infrastructure.repository import SqlMessagingStore
from connect.modules.portal.infrastructure.pro_models import ProShareRow
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.persistence.audit_log import SqlAuditLog

_ITEM_SOURCES = frozenset({"intake", "orders", "scheduling", "resupply", "compliance", "portal"})
"""Modules the work queue knows as a source; a send of any other is raised as `person`."""


class DirectoryRecipients:
    """What the directory holds: an active doctor's or place's fax number or email, and, for
    the portal, an active place. Only entries a person added (or that came from the existing
    product): one Intake added by itself from a fax it read is not a verified recipient."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def holds(self, tenant_id: UUID, channel: str, address: str) -> bool:
        plain = recipient_address(channel, address)
        if not plain:
            return False
        if channel == "fax":
            tail = plain[-10:]

            def digits(column: object) -> Any:
                return func.right(func.regexp_replace(column, "[^0-9]", "", "g"), 10)

            person = await self._session.scalar(
                select(DirectoryPersonRow.id)
                .where(
                    DirectoryPersonRow.tenant_id == tenant_id,
                    DirectoryPersonRow.active.is_(True),
                    DirectoryPersonRow.source != "intake",
                    digits(DirectoryPersonRow.fax) == tail,
                )
                .limit(1)
            )
            if person is not None:
                return True
            place = await self._session.scalar(
                select(DirectoryPlaceRow.id)
                .where(
                    DirectoryPlaceRow.tenant_id == tenant_id,
                    DirectoryPlaceRow.active.is_(True),
                    DirectoryPlaceRow.source != "intake",
                    digits(DirectoryPlaceRow.fax) == tail,
                )
                .limit(1)
            )
            return place is not None
        if channel == "email":
            found = await self._session.scalar(
                select(DirectoryPersonRow.id)
                .where(
                    DirectoryPersonRow.tenant_id == tenant_id,
                    DirectoryPersonRow.active.is_(True),
                    DirectoryPersonRow.source != "intake",
                    func.lower(func.trim(DirectoryPersonRow.email)) == plain,
                )
                .limit(1)
            )
            if found is not None:
                return True
            place = await self._session.scalar(
                select(DirectoryPlaceRow.id)
                .where(
                    DirectoryPlaceRow.tenant_id == tenant_id,
                    DirectoryPlaceRow.active.is_(True),
                    DirectoryPlaceRow.source != "intake",
                    func.lower(func.trim(DirectoryPlaceRow.email)) == plain,
                )
                .limit(1)
            )
            return place is not None
        if channel == "portal":
            try:
                place_id = UUID(plain)
            except ValueError:
                return False
            found = await self._session.scalar(
                select(DirectoryPlaceRow.id).where(
                    DirectoryPlaceRow.tenant_id == tenant_id,
                    DirectoryPlaceRow.id == place_id,
                    DirectoryPlaceRow.active.is_(True),
                    DirectoryPlaceRow.source != "intake",
                )
            )
            return found is not None
        return False


class OnFileReach:
    """A contact's addresses on file, asked of `contacts`: the ones their consent was given
    for and the ones on their record. Nothing else of the contact is read."""

    def __init__(self, session: AsyncSession) -> None:
        self._store = SqlContactStore(session)

    async def reach(self, tenant_id: UUID, contact_id: UUID) -> Reach:
        person = await self._store.get(tenant_id, contact_id)
        if person is None:
            return Reach(found=False)
        consent = await self._store.consent(tenant_id, person.id)
        return Reach(
            found=True,
            phone=consent.phone,
            email_address=consent.email_address,
            phone_on_file=person.mobile or person.phone,
            email_on_file=person.email,
        )


class RecipientNeedsYou:
    """A send that waits for its recipient to be confirmed, as a "Needs you" item."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_wait(
        self,
        tenant_id: UUID,
        *,
        module: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=details.get("kind", "recipient_not_verified"),
                record_type=record_type,
                record_id=record_id,
                summary=summary[:300],
                raised_by="recipient_check",
                raised_by_module="messaging",
                opened_at=utcnow(),
                severity="high",
                details=details,
                source=module if module in _ITEM_SOURCES else "person",  # type: ignore[arg-type]
            )
        )


class DocumentsEmailed:
    """Documents emailed since the time, for the preview."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def recent(self, tenant_id: UUID, since: datetime, limit: int) -> list[SentRecipient]:
        rows = await self._session.scalars(
            select(DocumentHistoryRow)
            .where(
                DocumentHistoryRow.tenant_id == tenant_id,
                DocumentHistoryRow.action == "emailed",
                DocumentHistoryRow.at >= since,
            )
            .order_by(DocumentHistoryRow.at.desc())
            .limit(limit)
        )
        return [
            SentRecipient(
                ref=str(row.id),
                channel="email",
                module="documents",
                at=row.at,
                status="sent",
                address=row.sent_to,
                record_type="document",
                record_id=row.document_id,
            )
            for row in rows
            if row.sent_to
        ]


class PortalShares:
    """Orders shared with a facility or lab since the time, for the preview."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def recent(self, tenant_id: UUID, since: datetime, limit: int) -> list[SentRecipient]:
        rows = await self._session.scalars(
            select(ProShareRow)
            .where(ProShareRow.tenant_id == tenant_id, ProShareRow.shared_at >= since)
            .order_by(ProShareRow.shared_at.desc())
            .limit(limit)
        )
        return [
            SentRecipient(
                ref=str(row.id),
                channel="portal",
                module="portal",
                at=row.shared_at,
                status="shared" if row.withdrawn_at is None else "withdrawn",
                address=str(row.place_id),
                record_type="order",
                record_id=row.order_id,
            )
            for row in rows
        ]


def recipient_gate(session: AsyncSession) -> RecipientGate:
    """The recipient check on a tenant's session, with every channel's sends for the
    preview."""
    sources: tuple[RecentSends, ...] = (
        MessagesSent(SqlMessagingStore(session)),
        DocumentsEmailed(session),
        PortalShares(session),
    )
    return RecipientGate(
        SqlRecipientStore(session),
        directory=DirectoryRecipients(session),
        consent=OnFileReach(session),
        waits=RecipientNeedsYou(session),
        sources=sources,
        audit=SqlAuditLog(session),
    )


class DocumentRecipients:
    """Documents' port: a file emailed waits when the check is on and the address is not
    verified. A document of a contact counts the contact's own addresses on file."""

    def __init__(self, session: AsyncSession) -> None:
        self._gate = recipient_gate(session)

    async def waits(
        self, tenant_id: UUID, *, channel: str, address: str, document: Document
    ) -> str:
        verdict = await self._gate.check(
            tenant_id,
            SendFacts(
                channel=channel,
                address=address,
                module="documents",
                record_type="document",
                record_id=document.id,
                contact_id=document.owner_id if document.owner_type == "contact" else None,
            ),
        )
        return verdict.why if verdict.waits else ""


class PortalRecipients:
    """The portal's port: an order shared with a place the directory did not get from a
    person waits when the check is on, until a person confirms the place."""

    def __init__(self, session: AsyncSession) -> None:
        self._gate = recipient_gate(session)

    async def waits(self, tenant_id: UUID, *, place_id: UUID, order_id: UUID) -> str:
        verdict = await self._gate.check(
            tenant_id,
            SendFacts(
                channel="portal",
                address=str(place_id),
                module="portal",
                record_type="order",
                record_id=order_id,
            ),
        )
        return verdict.why if verdict.waits else ""


class IntakeRecipients:
    """Intake's port: whether the check is on, and whether a person confirmed a number."""

    def __init__(self, session: AsyncSession) -> None:
        self._gate = recipient_gate(session)

    async def strict(self, tenant_id: UUID) -> bool:
        return await self._gate.is_on(tenant_id)

    async def confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        return await self._gate.confirmed(tenant_id, channel, address)

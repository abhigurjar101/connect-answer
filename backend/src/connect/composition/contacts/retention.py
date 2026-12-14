"""Patient-record retention (C0533), wired to the modules whose records it looks at.

`contacts` keeps the policy, the switch (off for every organization) and the marks. Here it
is told, from each module's own table in the organization's database, which records had no
activity since the cutoff: a patient (`contacts`: the record, and none of its orders,
documents or messages changed since), a document (`documents`), an order (`orders`) and a
message (`messaging`). Ids and dates only are read. A batch it marks is a "Needs you" item
(`workqueue`) for a person to approve. Nothing is deleted.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.contacts.application.retention import RetentionService
from connect.modules.contacts.domain.retention import NEEDS_YOU_KIND, PastRetention, RecordKind
from connect.modules.contacts.infrastructure.models import ContactPersonRow
from connect.modules.contacts.infrastructure.retention_repository import SqlRetentionStore
from connect.modules.documents.infrastructure.models import DocumentRow
from connect.modules.messaging.infrastructure.models import MessagingMessageRow
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.persistence.audit_log import SqlAuditLog


class RecordsPastRetention:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def past(
        self, tenant_id: UUID, record_kind: str, before: datetime, limit: int
    ) -> list[PastRetention]:
        kind: RecordKind
        if record_kind == "patient":
            kind = "patient"
            person = ContactPersonRow
            statement = (
                select(person.id, person.updated_at)
                .where(
                    person.tenant_id == tenant_id,
                    person.updated_at < before,
                    ~exists().where(
                        OrderRow.tenant_id == tenant_id,
                        OrderRow.contact_id == person.id,
                        OrderRow.updated_at >= before,
                    ),
                    ~exists().where(
                        DocumentRow.tenant_id == tenant_id,
                        DocumentRow.owner_type == "contact",
                        DocumentRow.owner_id == person.id,
                        DocumentRow.updated_at >= before,
                    ),
                    ~exists().where(
                        MessagingMessageRow.tenant_id == tenant_id,
                        MessagingMessageRow.contact_id == person.id,
                        MessagingMessageRow.created_at >= before,
                    ),
                )
                .order_by(person.updated_at)
            )
        elif record_kind == "document":
            kind = "document"
            statement = (
                select(DocumentRow.id, DocumentRow.updated_at)
                .where(DocumentRow.tenant_id == tenant_id, DocumentRow.updated_at < before)
                .order_by(DocumentRow.updated_at)
            )
        elif record_kind == "order":
            kind = "order"
            statement = (
                select(OrderRow.id, OrderRow.updated_at)
                .where(OrderRow.tenant_id == tenant_id, OrderRow.updated_at < before)
                .order_by(OrderRow.updated_at)
            )
        elif record_kind == "message":
            kind = "message"
            statement = (
                select(MessagingMessageRow.id, MessagingMessageRow.created_at)
                .where(
                    MessagingMessageRow.tenant_id == tenant_id,
                    MessagingMessageRow.created_at < before,
                )
                .order_by(MessagingMessageRow.created_at)
            )
        else:
            return []
        rows = await self._session.execute(statement.limit(limit))
        return [PastRetention(kind, row[0], row[1]) for row in rows]


class RetentionItems:
    """A batch marked for a person's approval, as one "Needs you" item."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_batch(self, tenant_id: UUID, batch_id: UUID, count: int, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=NEEDS_YOU_KIND,
                record_type="retention_batch",
                record_id=batch_id,
                summary=summary[:300],
                raised_by="retention",
                raised_by_module="contacts",
                opened_at=utcnow(),
                details={"count": str(count), "batch_id": str(batch_id)},
                source="person",
            )
        )


def retention_service(session: AsyncSession) -> RetentionService:
    """Patient-record retention on a tenant's session."""
    return RetentionService(
        SqlRetentionStore(session),
        RecordsPastRetention(session),
        needs_you=RetentionItems(session),
        audit=SqlAuditLog(session),
    )

"""Documents, and the wiring from a module's port to it.

`documents` imports no other module but `reference`'s types. Its lists are added to the
reference registry in `composition/reference/wiring.py`. The bytes are kept in one object store per
environment, the one Intake keeps its faxes in: a local folder on a developer's machine;
elsewhere none is connected yet, and a file asked of it is "not connected".

Since 3 December 2026 the service also asks other modules, here: `orders` whether a
document is the proof of a delivered order, `compliance` whether an order it belongs to
has a registered device (both keep it from being deactivated), and an order's owner and
assignee are told of a new document by a "Needs you" item in the work queue. A file's own
text layer goes into the search index; a document is emailed through the platform's mail
sender.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.messaging.email import build_email_sender
from connect.composition.messaging.recipients import DocumentRecipients
from connect.composition.reference.wiring import owner_lists
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.documents.text import PdfTextLayer
from connect.integrations.ports import Attachment, EmailWithAttachment, NotConnected
from connect.integrations.storage.local_fs import LocalFsObjectStore
from connect.modules.compliance.infrastructure.models import DeviceRow
from connect.modules.documents.api.dependencies import DocumentsRuntime, documents_on
from connect.modules.documents.application.ports import FileStore, Mailer, MailFile
from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.domain.documents import Document, Link
from connect.modules.documents.domain.lists import OWNER as DOCUMENTS_LISTS
from connect.modules.documents.domain.manage import ORDER_RECORD
from connect.modules.orders.infrastructure.delivery import DeliveryRow
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

LOCAL_FILES = ".local/intake-files"
ORDER_DOCUMENT_ADDED = "order_document_added"
"""The kind of "Needs you" item for a new document on an order."""

document_lists = owner_lists(DOCUMENTS_LISTS)


class NoFiles:
    """File storage has not been set up for this environment."""

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        raise NotConnected("File storage for faxes is not connected yet")

    async def get(self, *, key: str) -> bytes:
        raise NotConnected("File storage for faxes is not connected yet")


def object_store(settings: Settings) -> FileStore:
    """Where files are kept in this environment."""
    return LocalFsObjectStore(Path(LOCAL_FILES)) if settings.env == "local" else NoFiles()


def _orders_of(document: Document, links: Sequence[Link]) -> list[UUID]:
    found = [document.owner_id] if document.owner_type == ORDER_RECORD else []
    found += [link.owner_id for link in links if link.owner_type == ORDER_RECORD]
    return list(dict.fromkeys(found))


class DeliveredProof:
    """`orders`' word: the document is the signed proof of a delivered order."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def refuses(self, document: Document, links: Sequence[Link]) -> str:
        count = await self._session.scalar(
            select(func.count())
            .select_from(DeliveryRow)
            .where(
                DeliveryRow.tenant_id == document.tenant_id,
                DeliveryRow.proof_document_id == document.id,
                DeliveryRow.status == "delivered",
            )
        )
        return "it is the proof of a delivered order" if count else ""


class RegisteredDevice:
    """`compliance`' word: an order the document belongs to has a registered device that
    is still monitored."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def refuses(self, document: Document, links: Sequence[Link]) -> str:
        orders = _orders_of(document, links)
        if not orders:
            return ""
        count = await self._session.scalar(
            select(func.count())
            .select_from(DeviceRow)
            .where(
                DeviceRow.tenant_id == document.tenant_id,
                DeviceRow.order_id.in_(orders),
                DeviceRow.status != "ended",
            )
        )
        return "its order has a registered device" if count else ""


class OrderPeopleNotice:
    """A "Needs you" item for the order's owner and its assignee (each once, never the
    person who added the document), kept by the work queue. The owner is read when orders
    keeps one."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def document_added(
        self, tenant_id: UUID, order_id: UUID, document: Document, *, by: UUID | None
    ) -> None:
        order = await SqlOrderStore(self._session).get(tenant_id, order_id)
        if order is None:
            return
        owner: object = getattr(order, "owner_id", None)
        people = [
            person
            for person in dict.fromkeys((owner, order.assignee_id))
            if isinstance(person, UUID) and person != by
        ]
        if not people:
            return
        work = workqueue_service(self._session)
        what = document.title or document.kind
        for person in people:
            await work.raise_item(
                WorkItem(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    kind=ORDER_DOCUMENT_ADDED,
                    record_type=ORDER_RECORD,
                    record_id=order.id,
                    summary=f"A document was added to order {order.number}: {what}."[:300],
                    raised_by="documents",
                    raised_by_module="documents",
                    opened_at=utcnow(),
                    assigned_to=person,
                    details={"document_id": str(document.id), "kind": document.kind},
                    source="orders",
                )
            )


class SenderMailer:
    """The platform's mail sender, for a document emailed with its file attached."""

    def __init__(self, sender: EmailWithAttachment) -> None:
        self._sender = sender

    async def send(self, *, to: str, subject: str, body: str, attachment: MailFile) -> str:
        file = Attachment(attachment.name, attachment.content_type, attachment.data)
        try:
            return await asyncio.to_thread(
                self._sender.send_with_attachment,
                to=to,
                subject=subject,
                body=body,
                attachment=file,
            )
        except Exception as error:  # The provider's own error says nothing to keep.
            raise ServiceUnavailableError(
                "the email could not be sent: email is not set up or did not answer"
            ) from error


def document_service(
    session: AsyncSession, files: FileStore, *, mailer: Mailer | None = None
) -> DocumentService:
    """The documents on a tenant's session: what a module's own port is wired to. A
    version from before a redaction is opened only for a person holding
    `documents.originals.see`, and audited. Deactivating asks orders and compliance; an
    order's new document tells its owner and assignee."""
    return documents_on(
        session,
        files,
        document_lists(session),
        guards=(DeliveredProof(session), RegisteredDevice(session)),
        notices=OrderPeopleNotice(session),
        text=PdfTextLayer(),
        mailer=mailer,
        recipients=DocumentRecipients(session),
    )


def build_documents_runtime(settings: Settings) -> DocumentsRuntime:
    files = object_store(settings)
    mailer = SenderMailer(build_email_sender(settings))
    return DocumentsRuntime(
        files=files,
        lists=document_lists,
        service=lambda session: document_service(session, files, mailer=mailer),
    )

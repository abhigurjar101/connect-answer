"""A client's documents, their versions and links in the tenant's database. Every query
names the tenant."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.documents.domain.documents import (
    VERSION_ACTIONS,
    Document,
    DocumentSource,
    Link,
    Version,
    VersionAction,
)
from connect.modules.documents.infrastructure.models import (
    DocumentLinkRow,
    DocumentRow,
    DocumentVersionRow,
)

_ACTIONS: dict[str, VersionAction] = {action: action for action in VERSION_ACTIONS}


def _source(value: str) -> DocumentSource:
    if value == "intake":
        return "intake"
    if value == "legacy":
        return "legacy"
    return "person"


def _document(row: DocumentRow) -> Document:
    return Document(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=row.kind,
        title=row.title,
        owner_type=row.owner_type,
        owner_id=row.owner_id,
        content_type=row.content_type,
        storage_key=row.storage_key,
        received_at=row.received_at,
        updated_at=row.updated_at,
        size_bytes=row.size_bytes,
        page_count=row.page_count,
        sha256=row.sha256,
        version=row.version,
        created_by=row.created_by,
        active=row.active,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        note=row.note or "",
    )


def document_of(row: DocumentRow) -> Document:
    """A document from its row, for the other stores of this module."""
    return _document(row)


def _values(document: Document) -> dict[str, Any]:
    return {
        "kind": document.kind,
        "title": document.title,
        "owner_type": document.owner_type,
        "owner_id": document.owner_id,
        "content_type": document.content_type,
        "storage_key": document.storage_key,
        "size_bytes": document.size_bytes,
        "page_count": document.page_count,
        "sha256": document.sha256,
        "version": document.version,
        "updated_at": document.updated_at,
        "active": document.active,
        "note": document.note,
    }


def _version(row: DocumentVersionRow) -> Version:
    return Version(
        tenant_id=row.tenant_id,
        document_id=row.document_id,
        number=row.number,
        action=_ACTIONS.get(row.action, "received"),
        storage_key=row.storage_key,
        content_type=row.content_type,
        page_count=row.page_count,
        made_at=row.made_at,
        made_by=row.made_by,
        previous=row.previous,
        restores=row.restores,
        other_document_id=row.other_document_id,
        detail=row.detail,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        restricted=row.superseded_by_redaction,
    )


def _link(row: DocumentLinkRow) -> Link:
    return Link(
        id=row.id,
        tenant_id=row.tenant_id,
        document_id=row.document_id,
        owner_type=row.owner_type,
        owner_id=row.owner_id,
        created_at=row.created_at,
        created_by=row.created_by,
    )


class SqlDocumentStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, document_id: UUID) -> Document | None:
        found = await self.get_many(tenant_id, [document_id])
        return found[0] if found else None

    async def get_many(
        self, tenant_id: UUID, document_ids: Sequence[UUID]
    ) -> builtins.list[Document]:
        if not document_ids:
            return []
        rows = await self._session.scalars(
            select(DocumentRow)
            .where(DocumentRow.tenant_id == tenant_id, DocumentRow.id.in_(document_ids))
            .execution_options(populate_existing=True)
        )
        return [_document(row) for row in rows]

    async def of_owner(
        self,
        tenant_id: UUID,
        owner_type: str,
        owner_id: UUID,
        *,
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Document], int]:
        linked = select(DocumentLinkRow.document_id).where(
            DocumentLinkRow.tenant_id == tenant_id,
            DocumentLinkRow.owner_type == owner_type,
            DocumentLinkRow.owner_id == owner_id,
        )
        where = [
            DocumentRow.tenant_id == tenant_id,
            or_(
                (DocumentRow.owner_type == owner_type) & (DocumentRow.owner_id == owner_id),
                DocumentRow.id.in_(linked),
            ),
        ]
        if not include_inactive:
            where.append(DocumentRow.active.is_(True))
        total = await self._session.scalar(
            select(func.count()).select_from(DocumentRow).where(*where)
        )
        rows = await self._session.scalars(
            select(DocumentRow)
            .where(*where)
            .order_by(DocumentRow.received_at.desc(), DocumentRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_document(row) for row in rows], int(total or 0)

    async def add(self, document: Document) -> None:
        await self._session.execute(
            insert(DocumentRow).values(
                id=document.id,
                tenant_id=document.tenant_id,
                received_at=document.received_at,
                created_by=document.created_by,
                source=document.source,
                legacy_id=document.legacy_id,
                **_values(document),
            )
        )

    async def save(self, document: Document) -> None:
        await self._session.execute(
            update(DocumentRow)
            .where(DocumentRow.id == document.id, DocumentRow.tenant_id == document.tenant_id)
            .values(**_values(document))
        )

    async def versions(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Version]:
        rows = await self._session.scalars(
            select(DocumentVersionRow)
            .where(
                DocumentVersionRow.tenant_id == tenant_id,
                DocumentVersionRow.document_id == document_id,
            )
            .order_by(DocumentVersionRow.number)
            .execution_options(populate_existing=True)
        )
        return [_version(row) for row in rows]

    async def add_version(self, version: Version) -> None:
        await self._session.execute(
            insert(DocumentVersionRow).values(
                tenant_id=version.tenant_id,
                document_id=version.document_id,
                number=version.number,
                action=version.action,
                storage_key=version.storage_key,
                content_type=version.content_type,
                page_count=version.page_count,
                made_at=version.made_at,
                made_by=version.made_by,
                previous=version.previous,
                restores=version.restores,
                other_document_id=version.other_document_id,
                detail=version.detail,
                size_bytes=version.size_bytes,
                sha256=version.sha256,
                superseded_by_redaction=version.restricted,
            )
        )

    async def restrict(self, tenant_id: UUID, document_id: UUID, numbers: Sequence[int]) -> None:
        if not numbers:
            return
        await self._session.execute(
            update(DocumentVersionRow)
            .where(
                DocumentVersionRow.tenant_id == tenant_id,
                DocumentVersionRow.document_id == document_id,
                DocumentVersionRow.number.in_(list(numbers)),
            )
            .values(superseded_by_redaction=True)
        )

    async def links(self, tenant_id: UUID, document_id: UUID) -> builtins.list[Link]:
        rows = await self._session.scalars(
            select(DocumentLinkRow)
            .where(
                DocumentLinkRow.tenant_id == tenant_id,
                DocumentLinkRow.document_id == document_id,
            )
            .order_by(DocumentLinkRow.created_at, DocumentLinkRow.id)
        )
        return [_link(row) for row in rows]

    async def add_link(self, link: Link) -> None:
        await self._session.execute(
            insert(DocumentLinkRow).values(
                id=link.id,
                tenant_id=link.tenant_id,
                document_id=link.document_id,
                owner_type=link.owner_type,
                owner_id=link.owner_id,
                created_at=link.created_at,
                created_by=link.created_by,
            )
        )

    async def remove_link(self, tenant_id: UUID, link_id: UUID) -> None:
        await self._session.execute(
            delete(DocumentLinkRow).where(
                DocumentLinkRow.id == link_id, DocumentLinkRow.tenant_id == tenant_id
            )
        )

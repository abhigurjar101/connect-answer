"""What managing documents keeps in the tenant's database (t_0079): the upload settings,
the history of moves and emails, zips of many documents, and the search index of the
words on the pages, searched with PostgreSQL full-text search. Every query names the
tenant."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, insert, literal_column, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.documents.domain.documents import CONTENT_TYPES
from connect.modules.documents.domain.manage import (
    Bundle,
    DocumentQuery,
    HistoryAction,
    HistoryEntry,
    SearchHit,
    UploadSettings,
)
from connect.modules.documents.infrastructure.models import (
    DocumentBundleRow,
    DocumentHistoryRow,
    DocumentPageWordsRow,
    DocumentRow,
    DocumentSettingsRow,
)
from connect.modules.documents.infrastructure.repository import document_of

# Names and numbers are searched as written: no stemming, no stop words.
_SIMPLE = literal_column("'simple'::regconfig")


def _history(row: DocumentHistoryRow) -> HistoryEntry:
    action: HistoryAction = "emailed" if row.action == "emailed" else "moved"
    return HistoryEntry(
        id=row.id,
        tenant_id=row.tenant_id,
        document_id=row.document_id,
        action=action,
        at=row.at,
        by=row.by,
        note=row.note,
        from_owner_type=row.from_owner_type,
        from_owner_id=row.from_owner_id,
        to_owner_type=row.to_owner_type,
        to_owner_id=row.to_owner_id,
        sent_to=row.sent_to,
    )


def _bundle(row: DocumentBundleRow) -> Bundle:
    return Bundle(
        id=row.id,
        tenant_id=row.tenant_id,
        created_by=row.created_by,
        storage_key=row.storage_key,
        file_count=row.file_count,
        size_bytes=row.size_bytes,
        created_at=row.created_at,
        expires_at=row.expires_at,
        name=row.name,
    )


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _day(value: Any) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


class SqlManageStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID) -> UploadSettings | None:
        row = await self._session.get(DocumentSettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return UploadSettings(
            tenant_id=row.tenant_id,
            max_mb=row.max_mb,
            content_types=frozenset(row.content_types) & CONTENT_TYPES,
            max_files=row.max_files,
            notify_order_documents=row.notify_order_documents,
            bundle_hours=row.bundle_hours,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: UploadSettings) -> None:
        values = {
            "max_mb": settings.max_mb,
            "content_types": sorted(settings.content_types),
            "max_files": settings.max_files,
            "notify_order_documents": settings.notify_order_documents,
            "bundle_hours": settings.bundle_hours,
            "updated_at": settings.updated_at or datetime.now(UTC),
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            pg_insert(DocumentSettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=[DocumentSettingsRow.tenant_id], set_=values)
        )

    async def add_history(self, entry: HistoryEntry) -> None:
        await self._session.execute(
            insert(DocumentHistoryRow).values(
                id=entry.id,
                tenant_id=entry.tenant_id,
                document_id=entry.document_id,
                action=entry.action,
                at=entry.at,
                by=entry.by,
                note=entry.note,
                from_owner_type=entry.from_owner_type,
                from_owner_id=entry.from_owner_id,
                to_owner_type=entry.to_owner_type,
                to_owner_id=entry.to_owner_id,
                sent_to=entry.sent_to,
            )
        )

    async def history(self, tenant_id: UUID, document_id: UUID) -> builtins.list[HistoryEntry]:
        rows = await self._session.scalars(
            select(DocumentHistoryRow)
            .where(
                DocumentHistoryRow.tenant_id == tenant_id,
                DocumentHistoryRow.document_id == document_id,
            )
            .order_by(DocumentHistoryRow.at.desc(), DocumentHistoryRow.id)
        )
        return [_history(row) for row in rows]

    async def add_bundle(self, bundle: Bundle) -> None:
        await self._session.execute(
            insert(DocumentBundleRow).values(
                id=bundle.id,
                tenant_id=bundle.tenant_id,
                created_by=bundle.created_by,
                storage_key=bundle.storage_key,
                file_count=bundle.file_count,
                size_bytes=bundle.size_bytes,
                created_at=bundle.created_at,
                expires_at=bundle.expires_at,
                name=bundle.name,
            )
        )

    async def get_bundle(self, tenant_id: UUID, bundle_id: UUID) -> Bundle | None:
        row = await self._session.scalar(
            select(DocumentBundleRow).where(
                DocumentBundleRow.id == bundle_id, DocumentBundleRow.tenant_id == tenant_id
            )
        )
        return _bundle(row) if row is not None else None

    async def bundles(
        self, tenant_id: UUID, created_by: UUID, *, limit: int
    ) -> builtins.list[Bundle]:
        rows = await self._session.scalars(
            select(DocumentBundleRow)
            .where(
                DocumentBundleRow.tenant_id == tenant_id,
                DocumentBundleRow.created_by == created_by,
            )
            .order_by(DocumentBundleRow.created_at.desc(), DocumentBundleRow.id)
            .limit(limit)
        )
        return [_bundle(row) for row in rows]

    async def index_words(
        self,
        tenant_id: UUID,
        document_id: UUID,
        version: int,
        pages: Sequence[tuple[int, str]],
    ) -> None:
        await self._session.execute(
            delete(DocumentPageWordsRow).where(
                DocumentPageWordsRow.tenant_id == tenant_id,
                DocumentPageWordsRow.document_id == document_id,
            )
        )
        if not pages:
            return
        now = datetime.now(UTC)
        # One multi-row VALUES statement: `to_tsvector` is a SQL expression, which an
        # executemany list of parameters cannot carry.
        await self._session.execute(
            insert(DocumentPageWordsRow).values(
                [
                    {
                        "document_id": document_id,
                        "page": number,
                        "tenant_id": tenant_id,
                        "version": version,
                        "words": func.to_tsvector(_SIMPLE, text),
                        "indexed_at": now,
                    }
                    for number, text in pages
                ]
            )
        )

    async def search(
        self, tenant_id: UUID, query: DocumentQuery, *, limit: int, offset: int
    ) -> tuple[builtins.list[SearchHit], int]:
        where: list[ColumnElement[bool]] = [DocumentRow.tenant_id == tenant_id]
        if not query.include_inactive:
            where.append(DocumentRow.active.is_(True))
        if query.title:
            where.append(DocumentRow.title.ilike(_like(query.title), escape="\\"))
        if query.kind:
            where.append(DocumentRow.kind == query.kind)
        if query.owner_type:
            where.append(DocumentRow.owner_type == query.owner_type)
        if query.owner_id is not None:
            where.append(DocumentRow.owner_id == query.owner_id)
        if query.source:
            where.append(DocumentRow.source == query.source)
        if query.received_from is not None:
            where.append(DocumentRow.received_at >= _day(query.received_from))
        if query.received_to is not None:
            where.append(DocumentRow.received_at < _day(query.received_to) + timedelta(days=1))
        if not query.words:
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
            return [SearchHit(document_of(row)) for row in rows], int(total or 0)
        asked = func.websearch_to_tsquery(_SIMPLE, query.words)
        matched = (
            select(
                DocumentPageWordsRow.document_id.label("document_id"),
                func.array_agg(
                    aggregate_order_by(DocumentPageWordsRow.page, DocumentPageWordsRow.page)
                ).label("pages"),
            )
            .join(
                DocumentRow,
                (DocumentRow.id == DocumentPageWordsRow.document_id)
                & (DocumentRow.version == DocumentPageWordsRow.version),
            )
            .where(
                DocumentPageWordsRow.tenant_id == tenant_id,
                DocumentPageWordsRow.words.op("@@")(asked),
                *where,
            )
            .group_by(DocumentPageWordsRow.document_id)
            .subquery()
        )
        total = await self._session.scalar(select(func.count()).select_from(matched))
        found = await self._session.execute(
            select(DocumentRow, matched.c.pages)
            .join(matched, matched.c.document_id == DocumentRow.id)
            .order_by(DocumentRow.received_at.desc(), DocumentRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [
            SearchHit(document_of(row), tuple(int(page) for page in pages or ()))
            for row, pages in found.tuples()
        ], int(total or 0)

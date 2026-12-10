"""The template library in the tenant's own database (t_0082): one row per template as it
now is, and every version saved. Nothing is deleted."""

from __future__ import annotations

import builtins
from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Integer, Text, Uuid, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.messaging.domain.library import (
    LibraryKind,
    LibraryTemplate,
    LibraryVersion,
    kind_of,
)
from connect.platform.persistence.base import Base

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)


class LibraryTemplateRow(Base):
    __tablename__ = "messaging_library_templates"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    use: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    document_kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class LibraryVersionRow(Base):
    __tablename__ = "messaging_library_versions"

    template_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    saved_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    saved_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _template(row: LibraryTemplateRow) -> LibraryTemplate:
    return LibraryTemplate(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=kind_of(row.kind),
        use=row.use,
        name=row.name,
        title=row.title,
        body=row.body,
        document_kind=row.document_kind,
        version=row.version,
        active=row.active,
        is_default=row.is_default,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


class SqlLibraryStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(
        self, tenant_id: UUID, kind: LibraryKind | None, *, active_only: bool
    ) -> builtins.list[LibraryTemplate]:
        statement = select(LibraryTemplateRow).where(LibraryTemplateRow.tenant_id == tenant_id)
        if kind is not None:
            statement = statement.where(LibraryTemplateRow.kind == kind)
        if active_only:
            statement = statement.where(LibraryTemplateRow.active.is_(True))
        statement = statement.order_by(
            LibraryTemplateRow.kind, LibraryTemplateRow.use, LibraryTemplateRow.name
        )
        rows = await self._session.scalars(statement.execution_options(populate_existing=True))
        return [_template(row) for row in rows]

    async def get(self, tenant_id: UUID, template_id: UUID) -> LibraryTemplate | None:
        row = await self._session.scalar(
            select(LibraryTemplateRow)
            .where(LibraryTemplateRow.tenant_id == tenant_id, LibraryTemplateRow.id == template_id)
            .execution_options(populate_existing=True)
        )
        return _template(row) if row is not None else None

    async def save(self, template: LibraryTemplate, version: LibraryVersion) -> None:
        values = {
            "name": template.name,
            "title": template.title,
            "body": template.body,
            "document_kind": template.document_kind,
            "version": template.version,
            "updated_at": template.updated_at,
            "updated_by": template.updated_by,
        }
        await self._session.execute(
            insert(LibraryTemplateRow)
            .values(
                id=template.id,
                tenant_id=template.tenant_id,
                kind=template.kind,
                use=template.use,
                active=template.active,
                is_default=template.is_default,
                created_at=template.created_at,
                created_by=template.created_by,
                **values,
            )
            .on_conflict_do_update(index_elements=[LibraryTemplateRow.id], set_=values)
        )
        await self._session.execute(
            insert(LibraryVersionRow).values(
                template_id=version.template_id,
                version=version.version,
                tenant_id=template.tenant_id,
                name=version.name,
                title=version.title,
                body=version.body,
                saved_at=version.saved_at,
                saved_by=version.saved_by,
            )
        )

    async def set_state(self, template: LibraryTemplate) -> None:
        await self._session.execute(
            update(LibraryTemplateRow)
            .where(
                LibraryTemplateRow.tenant_id == template.tenant_id,
                LibraryTemplateRow.id == template.id,
            )
            .values(
                active=template.active,
                is_default=template.is_default,
                updated_at=template.updated_at,
                updated_by=template.updated_by,
            )
        )

    async def clear_default(self, tenant_id: UUID, kind: LibraryKind, use: str) -> None:
        await self._session.execute(
            update(LibraryTemplateRow)
            .where(
                LibraryTemplateRow.tenant_id == tenant_id,
                LibraryTemplateRow.kind == kind,
                LibraryTemplateRow.use == use,
                LibraryTemplateRow.is_default.is_(True),
            )
            .values(is_default=False)
        )

    async def versions(self, tenant_id: UUID, template_id: UUID) -> builtins.list[LibraryVersion]:
        rows = await self._session.scalars(
            select(LibraryVersionRow)
            .where(
                LibraryVersionRow.tenant_id == tenant_id,
                LibraryVersionRow.template_id == template_id,
            )
            .order_by(LibraryVersionRow.version.desc())
        )
        return [
            LibraryVersion(
                template_id=row.template_id,
                version=row.version,
                name=row.name,
                title=row.title,
                body=row.body,
                saved_at=row.saved_at,
                saved_by=row.saved_by,
            )
            for row in rows
        ]

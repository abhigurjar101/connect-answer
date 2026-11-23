"""SQL storage for which tenant has which module. A row means the tenant has the module."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Text, Uuid, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base


class TenantModuleRow(Base):
    __tablename__ = "tenant_modules"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    module_key: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    enabled_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)


class SqlModuleStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enabled_for(self, tenant_ids: list[UUID]) -> dict[UUID, frozenset[str]]:
        if not tenant_ids:
            return {}
        rows = await self._session.execute(
            select(TenantModuleRow.tenant_id, TenantModuleRow.module_key).where(
                TenantModuleRow.tenant_id.in_(tenant_ids)
            )
        )
        found: dict[UUID, set[str]] = {}
        for tenant_id, key in rows:
            found.setdefault(tenant_id, set()).add(key)
        return {tenant_id: frozenset(keys) for tenant_id, keys in found.items()}

    async def enabled(self, tenant_id: UUID) -> frozenset[str]:
        """The modules one tenant has. This is `ModuleAccess` from the platform."""
        return (await self.enabled_for([tenant_id])).get(tenant_id, frozenset())

    async def enable(self, tenant_id: UUID, module: str, *, by: UUID, now: datetime) -> None:
        await self._session.execute(
            insert(TenantModuleRow)
            .values(tenant_id=tenant_id, module_key=module, enabled_at=now, enabled_by=by)
            .on_conflict_do_nothing()
        )

    async def disable(self, tenant_id: UUID, module: str) -> None:
        await self._session.execute(
            delete(TenantModuleRow).where(
                TenantModuleRow.tenant_id == tenant_id, TenantModuleRow.module_key == module
            )
        )

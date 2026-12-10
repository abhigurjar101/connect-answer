"""An order type's versions and links in the organization's database (t_0107)."""

from __future__ import annotations

import builtins
import json
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.type_versions import TypeLinks, TypeVersion

_COLUMNS = "id, tenant_id, order_type, version, at, by_user, changed, snapshot, note"


def _version(row: Any) -> TypeVersion:
    snapshot = row.snapshot
    if isinstance(snapshot, str):
        snapshot = json.loads(snapshot)
    return TypeVersion(
        id=row.id,
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        version=int(row.version),
        at=row.at,
        by=row.by_user,
        changed=tuple(row.changed or ()),
        snapshot=cast(dict[str, Any], snapshot or {}),
        note=row.note or "",
    )


class SqlTypeVersionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest_version(self, tenant_id: UUID, order_type: str) -> TypeVersion | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM public.order_type_versions"
                    " WHERE tenant_id = :t AND order_type = :c ORDER BY version DESC LIMIT 1"
                ),
                {"t": tenant_id, "c": order_type},
            )
        ).first()
        return _version(row) if row is not None else None

    async def add_version(self, version: TypeVersion) -> None:
        await self._session.execute(
            text(
                "INSERT INTO public.order_type_versions"
                " (id, tenant_id, order_type, version, at, by_user, changed, snapshot, note)"
                " VALUES (:id, :t, :c, :v, :at, :by, :changed, CAST(:snapshot AS jsonb), :note)"
            ),
            {
                "id": version.id,
                "t": version.tenant_id,
                "c": version.order_type,
                "v": version.version,
                "at": version.at,
                "by": version.by,
                "changed": list(version.changed),
                "snapshot": json.dumps(version.snapshot, sort_keys=True, default=str),
                "note": version.note,
            },
        )

    async def versions(self, tenant_id: UUID, order_type: str) -> builtins.list[TypeVersion]:
        rows = await self._session.execute(
            text(
                f"SELECT {_COLUMNS} FROM public.order_type_versions"
                " WHERE tenant_id = :t AND order_type = :c ORDER BY version DESC LIMIT 500"
            ),
            {"t": tenant_id, "c": order_type},
        )
        return [_version(r) for r in rows]

    async def version(self, tenant_id: UUID, order_type: str, number: int) -> TypeVersion | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM public.order_type_versions"
                    " WHERE tenant_id = :t AND order_type = :c AND version = :v"
                ),
                {"t": tenant_id, "c": order_type, "v": number},
            )
        ).first()
        return _version(row) if row is not None else None

    async def links(self, tenant_id: UUID, order_type: str) -> TypeLinks | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT tenant_id, order_type, capabilities, product_ids, updated_at,"
                    " updated_by FROM public.order_type_links"
                    " WHERE tenant_id = :t AND order_type = :c"
                ),
                {"t": tenant_id, "c": order_type},
            )
        ).first()
        if row is None:
            return None
        return TypeLinks(
            tenant_id=row.tenant_id,
            order_type=row.order_type,
            capabilities=tuple(row.capabilities or ()),
            product_ids=tuple(row.product_ids or ()),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_links(self, links: TypeLinks) -> None:
        await self._session.execute(
            text(
                "INSERT INTO public.order_type_links"
                " (tenant_id, order_type, capabilities, product_ids, updated_at, updated_by)"
                " VALUES (:t, :c, :caps, CAST(:products AS uuid[]), :at, :by)"
                " ON CONFLICT (tenant_id, order_type) DO UPDATE SET"
                " capabilities = EXCLUDED.capabilities, product_ids = EXCLUDED.product_ids,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {
                "t": links.tenant_id,
                "c": links.order_type,
                "caps": list(links.capabilities),
                "products": [str(p) for p in links.product_ids],
                "at": links.updated_at,
                "by": links.updated_by,
            },
        )

"""Read-only counts over monitored devices, for the reports `reporting` runs. Nothing
here changes a record, and no usage, serial or reference is read."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.compliance.infrastructure.models import DeviceRow


class SqlComplianceReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def devices_by_status(
        self, tenant_id: UUID, setup_from: date | None = None, setup_to: date | None = None
    ) -> list[dict[str, Any]]:
        """Devices by item code and status, for the devices set up in the days."""
        where: list[Any] = [DeviceRow.tenant_id == tenant_id]
        if setup_from is not None:
            where.append(DeviceRow.setup_on >= setup_from)
        if setup_to is not None:
            where.append(DeviceRow.setup_on <= setup_to)
        rows = await self._session.execute(
            select(DeviceRow.item_code, DeviceRow.status, func.count())
            .where(*where)
            .group_by(DeviceRow.item_code, DeviceRow.status)
            .order_by(DeviceRow.item_code, DeviceRow.status)
        )
        return [{"item_code": c, "status": s, "devices": int(n)} for c, s, n in rows]

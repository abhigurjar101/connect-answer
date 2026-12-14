"""What a product code is called, for pages people outside the office read (the patient
and provider portals): the organization's own inventory name, else the HCPCS short
description."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.inventory.wiring import inventory_service
from connect.modules.reference.application.hcpcs import HcpcsReference
from connect.modules.reference.infrastructure.hcpcs_repository import SqlHcpcsStore

log = structlog.get_logger(__name__)


async def product_names(
    session: AsyncSession, tenant_id: UUID, codes: Sequence[str]
) -> dict[str, str]:
    """What each code is called: the client's own inventory item of that code (or billed
    under it), else the HCPCS short description. Unknown codes are left out."""
    wanted = sorted({c for c in codes if c})
    if not wanted:
        return {}
    names: dict[str, str] = {}
    inventory = inventory_service(session)
    for code in wanted:
        items, _ = await inventory.items(tenant_id, search=code, active_only=False, limit=10)
        for item in items:
            if code in (item.code, item.billing_code):
                names[code] = item.name
                break
    missing = [c for c in wanted if c not in names]
    if missing:
        try:
            async with session.begin_nested():
                found = await HcpcsReference(SqlHcpcsStore(session)).codes(tenant_id, missing)
        except Exception as error:  # the reference list may not be loaded
            log.info("product_names.hcpcs_unread", error=type(error).__name__)
            found = {}
        for code, described in found.items():
            if described.short_description:
                names[code] = described.short_description
    return names

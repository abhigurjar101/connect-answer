"""Telling workers that a tenant has due work, without them opening every tenant database
(blueprint 08 §6, ADR-017 D2).

A tenant session that commits outbox rows upserts `tenant_work_item(tenant, 'outbox')` in the
platform database. The worker claims due items, relays that tenant's outbox, and a slow
sweep over every active tenant catches an announcement that was lost (the announcement is
written after the tenant commit, in another database).
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

WorkKind = Literal["outbox", "workflow", "retention"]
CLAIM = timedelta(minutes=2)


async def announce(
    platform: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
    kind: WorkKind = "outbox",
    *,
    due_at: datetime | None = None,
) -> None:
    """Mark the tenant as having work due now (or at `due_at`). An earlier due time wins."""
    async with platform() as session:
        await session.execute(
            text(
                "INSERT INTO tenant_work_item (id, tenant_id, kind, due_at)"
                " VALUES (:id, :tenant, :kind, :due)"
                " ON CONFLICT (tenant_id, kind) DO UPDATE"
                " SET due_at = least(tenant_work_item.due_at, excluded.due_at)"
            ),
            {"id": new_id(), "tenant": tenant_id, "kind": kind, "due": due_at or utcnow()},
        )
        await session.commit()


async def claim_due(
    platform: async_sessionmaker[AsyncSession], kind: WorkKind = "outbox", *, limit: int = 50
) -> list[UUID]:
    """Claim tenants whose work is due, oldest first. A claim lasts two minutes; one that
    expires (a worker died) can be claimed again."""
    now = utcnow()
    claim_id = secrets.token_hex(8)
    async with platform() as session:
        rows = (
            await session.execute(
                text(
                    "UPDATE tenant_work_item SET claim_id = :claim, claim_expires_at = :until"
                    " WHERE id IN (SELECT id FROM tenant_work_item WHERE kind = :kind"
                    " AND due_at <= :now AND (claim_expires_at IS NULL OR claim_expires_at < :now)"
                    " ORDER BY due_at LIMIT :limit FOR UPDATE SKIP LOCKED)"
                    " RETURNING tenant_id"
                ),
                {"claim": claim_id, "until": now + CLAIM, "kind": kind, "now": now, "limit": limit},
            )
        ).all()
        await session.commit()
    return [row.tenant_id for row in rows]


async def finish(
    platform: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
    kind: WorkKind = "outbox",
    *,
    next_due: datetime | None = None,
) -> None:
    """Done for now. With `next_due` (a retry is scheduled) the item stays for then."""
    async with platform() as session:
        if next_due is None:
            await session.execute(
                text(
                    "DELETE FROM tenant_work_item WHERE tenant_id = :tenant AND kind = :kind"
                    " AND claim_id IS NOT NULL"
                ),
                {"tenant": tenant_id, "kind": kind},
            )
        else:
            await session.execute(
                text(
                    "UPDATE tenant_work_item SET due_at = :due, claim_id = NULL,"
                    " claim_expires_at = NULL WHERE tenant_id = :tenant AND kind = :kind"
                ),
                {"tenant": tenant_id, "kind": kind, "due": next_due},
            )
        await session.commit()

"""What the revenue review reads of billing's own tables: paid and denied remittance lines
matched to claim lines, charges, rentals, and a claim's reason codes. Read only."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import date
from typing import Any, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.revenue import OpenCharge, PaidLine, RentalState
from connect.modules.billing.infrastructure.models import (
    AckRow,
    ChargeRow,
    ClaimRow,
    RemittanceLineRow,
    RentalRow,
)

MAX_ROWS = 5000


def _adjustments(raw: object) -> list[tuple[str, str, int]]:
    found: list[tuple[str, str, int]] = []
    if not isinstance(raw, list):
        return found
    for entry in cast(list[Any], raw):
        if not isinstance(entry, dict):
            continue
        item = cast(dict[str, Any], entry)
        try:
            amount = int(item.get("amount_cents") or 0)
        except TypeError, ValueError:
            amount = 0
        found.append((str(item.get("group") or ""), str(item.get("reason") or ""), amount))
    return found


class SqlRevenueFacts:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def paid_lines(self, tenant_id: UUID, since: date) -> builtins.list[PaidLine]:
        rows = await self._session.execute(
            select(RemittanceLineRow, ClaimRow.number, ClaimRow.payer_id)
            .join(ClaimRow, ClaimRow.id == RemittanceLineRow.claim_id)
            .where(
                RemittanceLineRow.tenant_id == tenant_id,
                ClaimRow.tenant_id == tenant_id,
                RemittanceLineRow.claim_line_id.is_not(None),
                RemittanceLineRow.kind == "payment",
                RemittanceLineRow.status.in_(("posted", "denied")),
                RemittanceLineRow.service_from >= since,
            )
            .order_by(RemittanceLineRow.service_from.desc())
            .limit(MAX_ROWS)
        )
        found: list[PaidLine] = []
        for line, number, payer_id in rows.tuples():
            patient = sum(a for g, _, a in _adjustments(line.adjustments) if g.upper() == "PR")
            found.append(
                PaidLine(
                    claim_id=cast(UUID, line.claim_id),
                    claim_number=number,
                    payer_id=payer_id or "",
                    code=line.code,
                    units=line.units,
                    service_from=line.service_from,
                    paid_cents=line.paid_cents,
                    patient_cents=patient,
                    denied=line.status == "denied" or (line.paid_cents <= 0 and patient <= 0),
                    modifiers=tuple(line.modifiers or ()),
                )
            )
        return found

    async def charged_items(
        self, tenant_id: UUID, order_item_ids: Sequence[UUID]
    ) -> frozenset[UUID]:
        if not order_item_ids:
            return frozenset()
        found = await self._session.scalars(
            select(ChargeRow.order_item_id).where(
                ChargeRow.tenant_id == tenant_id,
                ChargeRow.order_item_id.in_(list(order_item_ids)),
                ChargeRow.status != "void",
            )
        )
        return frozenset(found)

    async def open_charges(self, tenant_id: UUID) -> builtins.list[OpenCharge]:
        rows = await self._session.scalars(
            select(ChargeRow)
            .where(ChargeRow.tenant_id == tenant_id, ChargeRow.status == "open")
            .order_by(ChargeRow.created_at)
            .limit(MAX_ROWS)
        )
        return [
            OpenCharge(
                charge_id=row.id,
                order_id=row.order_id,
                code=row.code,
                created_on=row.created_at.date(),
            )
            for row in rows
        ]

    async def rentals(self, tenant_id: UUID) -> builtins.list[RentalState]:
        rows = await self._session.scalars(
            select(RentalRow)
            .where(RentalRow.tenant_id == tenant_id, RentalRow.status == "active")
            .order_by(RentalRow.starts_on)
            .limit(MAX_ROWS)
        )
        return [
            RentalState(
                rental_id=row.id,
                order_id=row.order_id,
                code=row.code,
                starts_on=row.starts_on,
                cap_months=row.cap_months,
                months_charged=row.months_charged,
                active=row.status == "active",
            )
            for row in rows
        ]

    async def claim_codes(self, tenant_id: UUID, claim_id: UUID) -> tuple[str, ...] | None:
        claim = await self._session.get(ClaimRow, claim_id)
        if claim is None or claim.tenant_id != tenant_id:
            return None
        lines = await self._session.scalars(
            select(RemittanceLineRow).where(
                RemittanceLineRow.tenant_id == tenant_id,
                RemittanceLineRow.claim_id == claim_id,
            )
        )
        codes: list[str] = []
        for line in lines:
            if line.status != "denied" and line.paid_cents > 0:
                continue
            for group, reason, _ in _adjustments(line.adjustments):
                if not reason:
                    continue
                codes.append(f"{group.upper()}-{reason.upper()}" if group else reason.upper())
        acks = await self._session.scalars(
            select(AckRow).where(
                AckRow.tenant_id == tenant_id,
                AckRow.claim_id == claim_id,
                AckRow.state == "rejected",
            )
        )
        for ack in acks:
            codes.extend(str(c).upper() for c in ack.codes or [] if str(c).strip())
        return tuple(dict.fromkeys(codes))

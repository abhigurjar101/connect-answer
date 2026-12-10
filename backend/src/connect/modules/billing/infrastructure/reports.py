"""Read-only figures over claims, the ledger, payments and remittances, for the reports
`reporting` runs. Nothing here changes a record and nothing sealed is read.

Receivables are the ledger's sums by party (what the payer or the patient still owes),
aged from each charge's first day of service. A posting with no charge (a patient's
payment kept on account) is not aged.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.infrastructure.models import (
    ChargeRow,
    ClaimRow,
    LedgerEntryRow,
    PaymentRow,
    RemittanceLineRow,
    RemittanceRow,
)
from connect.platform.persistence.report_sql import age_bucket, aging_bucket

MAX_DENIED_LINES = 20_000


def _start(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)


class SqlBillingReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def claims_by_status_and_age(
        self,
        tenant_id: UUID,
        as_of: date,
        created_from: date | None = None,
        created_to: date | None = None,
    ) -> list[dict[str, Any]]:
        where: list[Any] = [ClaimRow.tenant_id == tenant_id]
        if created_from is not None:
            where.append(ClaimRow.created_at >= _start(created_from))
        if created_to is not None:
            where.append(ClaimRow.created_at < _start(created_to + timedelta(days=1)))
        inner = (
            select(
                ClaimRow.status.label("status"),
                age_bucket(ClaimRow.created_at, as_of).label("age"),
                ClaimRow.total_cents.label("total"),
            )
            .where(*where)
            .subquery()
        )
        rows = await self._session.execute(
            select(inner.c.status, inner.c.age, func.count(), func.sum(inner.c.total))
            .group_by(inner.c.status, inner.c.age)
            .order_by(inner.c.status, inner.c.age)
        )
        return [
            {"status": s, "age": a, "claims": int(n), "billed": int(t or 0)} for s, a, n, t in rows
        ]

    async def receivables(self, tenant_id: UUID, as_of: date, party: str) -> list[dict[str, Any]]:
        """What is still owed by `insurance` (by payer) or `patient` (by contact), aged."""
        inner = (
            select(
                func.coalesce(ClaimRow.payer_id, "").label("payer"),
                LedgerEntryRow.contact_id.label("contact_id"),
                aging_bucket(ChargeRow.service_from, as_of).label("age"),
                LedgerEntryRow.amount_cents.label("amount"),
            )
            .join(ChargeRow, ChargeRow.id == LedgerEntryRow.charge_id)
            .outerjoin(ClaimRow, ClaimRow.id == LedgerEntryRow.claim_id)
            .where(
                LedgerEntryRow.tenant_id == tenant_id,
                LedgerEntryRow.party == party,
                LedgerEntryRow.at < _start(as_of + timedelta(days=1)),
            )
            .subquery()
        )
        key = inner.c.payer if party == "insurance" else inner.c.contact_id
        rows = await self._session.execute(
            select(key, inner.c.age, func.sum(inner.c.amount))
            .group_by(key, inner.c.age)
            .having(func.sum(inner.c.amount) != 0)
            .order_by(key, inner.c.age)
        )
        name = "payer" if party == "insurance" else "contact_id"
        return [{name: k, "age": a, "balance": int(b)} for k, a, b in rows]

    async def payments_by_day(
        self, tenant_id: UUID, start: date, end: date
    ) -> list[dict[str, Any]]:
        """Money received by day: patient payments as received (a refund is not taken
        off) and payer remittances posted, by the day paid."""
        patients = select(
            func.date(func.timezone("UTC", PaymentRow.received_at)).label("day"),
            literal("patient").label("source"),
            PaymentRow.amount_cents.label("amount"),
        ).where(
            PaymentRow.tenant_id == tenant_id,
            PaymentRow.received_at >= _start(start),
            PaymentRow.received_at < _start(end + timedelta(days=1)),
        )
        payers = select(
            RemittanceRow.paid_on.label("day"),
            literal("payer").label("source"),
            RemittanceRow.total_cents.label("amount"),
        ).where(
            RemittanceRow.tenant_id == tenant_id,
            RemittanceRow.posted_at.is_not(None),
            RemittanceRow.paid_on >= start,
            RemittanceRow.paid_on <= end,
        )
        both = union_all(patients, payers).subquery()
        rows = await self._session.execute(
            select(both.c.day, both.c.source, func.count(), func.sum(both.c.amount))
            .group_by(both.c.day, both.c.source)
            .order_by(both.c.day, both.c.source)
        )
        return [
            {"day": d, "source": s, "payments": int(n), "amount": int(a or 0)}
            for d, s, n, a in rows
        ]

    async def denials_by_reason(
        self, tenant_id: UUID, start: date, end: date
    ) -> list[dict[str, Any]]:
        """Remittance lines a payer denied, by the adjustment group and reason it gave."""
        rows = await self._session.execute(
            select(RemittanceLineRow.adjustments, RemittanceLineRow.billed_cents)
            .join(RemittanceRow, RemittanceRow.id == RemittanceLineRow.remittance_id)
            .where(
                RemittanceLineRow.tenant_id == tenant_id,
                RemittanceLineRow.status == "denied",
                RemittanceRow.paid_on >= start,
                RemittanceRow.paid_on <= end,
            )
            .limit(MAX_DENIED_LINES)
        )
        totals: dict[tuple[str, str], list[int]] = {}
        for adjustments, billed in rows:
            reasons = [
                (str(a.get("group", "")), str(a.get("reason", "")))
                for a in adjustments
                if isinstance(a, dict)
            ] or [("", "")]
            group, reason = reasons[0]
            entry = totals.setdefault((group, reason), [0, 0])
            entry[0] += 1
            entry[1] += int(billed)
        return [
            {"group": g, "reason": r, "lines": n, "billed": b}
            for (g, r), (n, b) in sorted(totals.items(), key=lambda item: -item[1][0])
        ]

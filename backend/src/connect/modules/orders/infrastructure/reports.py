"""Read-only counts over orders, for the modules that report on them (crm's referral
counts, and the reports `reporting` runs). Nothing here changes a record.

A referral is an order that names the referrer's NPI and is not cancelled, counted on the
server's (UTC) day the order was made.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.infrastructure.models import OrderRow
from connect.platform.persistence.report_sql import age_bucket

Period = Literal["day", "week", "month"]


def _start(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)


def period_start(day: date, period: Period) -> date:
    if period == "week":
        return day - timedelta(days=day.weekday())
    if period == "month":
        return day.replace(day=1)
    return day


def period_starts(start: date, end: date, period: Period) -> list[date]:
    """The first day of each period that touches the days, oldest first."""
    found: list[date] = []
    day = period_start(start, period)
    while day <= end:
        found.append(day)
        if period == "day":
            day += timedelta(days=1)
        elif period == "week":
            day += timedelta(days=7)
        else:
            day = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return found


class SqlOrderReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def referrals(
        self,
        tenant_id: UUID,
        npis: Sequence[str],
        start: date,
        end: date,
        period: Period | None,
    ) -> list[tuple[str, date | None, int]]:
        """How many orders named each NPI in the days, per period when one is given."""
        if not npis:
            return []
        where: list[Any] = [
            OrderRow.tenant_id == tenant_id,
            OrderRow.prescriber_npi.in_(list(npis)),
            OrderRow.status != "cancelled",
            OrderRow.created_at >= _start(start),
            OrderRow.created_at < _start(end + timedelta(days=1)),
        ]
        if period is None:
            rows = await self._session.execute(
                select(OrderRow.prescriber_npi, func.count())
                .where(*where)
                .group_by(OrderRow.prescriber_npi)
            )
            return [(str(npi), None, int(count)) for npi, count in rows]
        bucket = func.date(func.date_trunc(period, func.timezone("UTC", OrderRow.created_at)))
        rows = await self._session.execute(
            select(OrderRow.prescriber_npi, bucket, func.count())
            .where(*where)
            .group_by(OrderRow.prescriber_npi, bucket)
        )
        return [(str(npi), first, int(count)) for npi, first, count in rows]

    async def by_status_and_age(
        self,
        tenant_id: UUID,
        as_of: date,
        created_from: date | None = None,
        created_to: date | None = None,
    ) -> list[dict[str, Any]]:
        """Orders by status and how long ago they were made (UTC days)."""
        where: list[Any] = [OrderRow.tenant_id == tenant_id]
        if created_from is not None:
            where.append(OrderRow.created_at >= _start(created_from))
        if created_to is not None:
            where.append(OrderRow.created_at < _start(created_to + timedelta(days=1)))
        inner = (
            select(
                OrderRow.status.label("status"),
                age_bucket(OrderRow.created_at, as_of).label("age"),
            )
            .where(*where)
            .subquery()
        )
        rows = await self._session.execute(
            select(inner.c.status, inner.c.age, func.count())
            .group_by(inner.c.status, inner.c.age)
            .order_by(inner.c.status, inner.c.age)
        )
        return [
            {"status": status, "age": bucket, "orders": int(count)}
            for status, bucket, count in rows
        ]

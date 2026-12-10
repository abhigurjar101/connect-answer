"""The eligibility provider's payer catalogue and its call budget, in the shared platform
database: both are the provider's, the same for every organization.

- `eligibility_payer_catalogue`: each payer the provider lists, whether it reaches it for
  eligibility, and the payer's rules for a request once fetched. Business data.
- `eligibility_call_budget`: calls taken per second and per day, per provider. Every call to
  the provider takes one first (sign-in and polling too), so the provider's own limits hold
  across every process and organization.

Each call opens its own short platform session, so the budget is shared even while a
tenant's transaction is still open.
"""

from __future__ import annotations

import asyncio
import builtins
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.integrations.ports import SourcePayer
from connect.modules.coverage.application.check_ports import CataloguePayer
from connect.modules.coverage.domain.checks import Requirement, Requirements
from connect.platform.common.time import utcnow


def rules_json(rules: Requirements) -> dict[str, Any]:
    return {
        "fields": [
            {
                "name": f.name,
                "required": f.required,
                "label": f.label,
                "pattern": f.pattern,
                "max_length": f.max_length,
                "values": list(f.values),
                "known": f.known,
            }
            for f in rules.fields
        ],
        "alternatives": [list(combo) for combo in rules.alternatives],
        "service_types": list(rules.service_types),
    }


def rules_of(payer_id: str, data: Mapping[str, Any]) -> Requirements:
    fields = cast(list[Mapping[str, Any]], data.get("fields") or [])
    return Requirements(
        payer_id=payer_id,
        fields=tuple(
            Requirement(
                name=str(f.get("name") or ""),
                required=bool(f.get("required")),
                label=str(f.get("label") or ""),
                pattern=str(f.get("pattern") or ""),
                max_length=int(cast(int, f.get("max_length") or 0)),
                values=tuple(str(v) for v in cast(list[Any], f.get("values") or [])),
                known=bool(f.get("known", True)),
            )
            for f in fields
            if f.get("name")
        ),
        alternatives=tuple(
            tuple(str(x) for x in cast(list[Any], combo))
            for combo in cast(list[Any], data.get("alternatives") or [])
        ),
        service_types=tuple(str(x) for x in cast(list[Any], data.get("service_types") or [])),
        from_provider=True,
    )


def _payer(row: Any) -> CataloguePayer:
    return CataloguePayer(
        payer_id=str(row.payer_id),
        name=str(row.name),
        eligibility=cast(bool | None, row.eligibility),
        refreshed_at=cast(datetime, row.refreshed_at),
        rules_at=cast(datetime | None, row.rules_at),
    )


class SqlPayerCatalogue:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def page(
        self, source: str, *, q: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[CataloguePayer], int]:
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        async with self._sessions() as session:
            total = await session.scalar(
                text(
                    "SELECT count(*) FROM public.eligibility_payer_catalogue WHERE source = :s"
                    " AND (payer_id ILIKE :p ESCAPE '\\' OR name ILIKE :p ESCAPE '\\')"
                ),
                {"s": source, "p": pattern},
            )
            rows = await session.execute(
                text(
                    "SELECT payer_id, name, eligibility, refreshed_at, rules_at"
                    " FROM public.eligibility_payer_catalogue WHERE source = :s"
                    " AND (payer_id ILIKE :p ESCAPE '\\' OR name ILIKE :p ESCAPE '\\')"
                    " ORDER BY lower(name), payer_id LIMIT :l OFFSET :o"
                ),
                {"s": source, "p": pattern, "l": limit, "o": offset},
            )
            return [_payer(row) for row in rows], int(total or 0)

    async def payer(self, source: str, payer_id: str) -> CataloguePayer | None:
        async with self._sessions() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT payer_id, name, eligibility, refreshed_at, rules_at"
                        " FROM public.eligibility_payer_catalogue"
                        " WHERE source = :s AND upper(payer_id) = upper(:p)"
                    ),
                    {"s": source, "p": payer_id},
                )
            ).first()
            return _payer(row) if row is not None else None

    async def count(self, source: str) -> int:
        async with self._sessions() as session:
            found = await session.scalar(
                text("SELECT count(*) FROM public.eligibility_payer_catalogue WHERE source = :s"),
                {"s": source},
            )
            return int(found or 0)

    async def listed_at(self, source: str) -> datetime | None:
        async with self._sessions() as session:
            return await session.scalar(
                text(
                    "SELECT max(refreshed_at) FROM public.eligibility_payer_catalogue"
                    " WHERE source = :s"
                ),
                {"s": source},
            )

    async def rules(self, source: str, payer_id: str) -> Requirements | None:
        async with self._sessions() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT payer_id, rules FROM public.eligibility_payer_catalogue"
                        " WHERE source = :s AND upper(payer_id) = upper(:p)"
                        " AND rules IS NOT NULL"
                    ),
                    {"s": source, "p": payer_id},
                )
            ).first()
            if row is None:
                return None
            return rules_of(str(row.payer_id), cast(Mapping[str, Any], row.rules))

    async def want(self, source: str, payer_id: str, at: datetime) -> None:
        async with self._sessions() as session:
            # A payer in use is recorded even before the payer list has ever been fetched,
            # so the rules job finds it. The list fills in its name and flags later.
            await session.execute(
                text(
                    "INSERT INTO public.eligibility_payer_catalogue"
                    " (source, payer_id, name, eligibility, refreshed_at)"
                    " SELECT CAST(:s AS varchar), CAST(:p AS varchar), CAST(:p AS varchar), NULL,"
                    " CAST('1970-01-01T00:00:00+00' AS timestamptz)"
                    " WHERE NOT EXISTS (SELECT 1 FROM public.eligibility_payer_catalogue"
                    " WHERE source = :s AND upper(payer_id) = upper(:p))"
                    " ON CONFLICT (source, payer_id) DO NOTHING"
                ),
                {"s": source, "p": payer_id[:80]},
            )
            await session.execute(
                text(
                    "UPDATE public.eligibility_payer_catalogue"
                    " SET wanted_at = CAST(:at AS timestamptz)"
                    " WHERE source = :s AND upper(payer_id) = upper(:p)"
                    " AND (wanted_at IS NULL"
                    " OR wanted_at < CAST(:at AS timestamptz) - interval '1 hour')"
                ),
                {"s": source, "p": payer_id, "at": at},
            )
            await session.commit()

    async def save_listing(self, source: str, payers: Sequence[SourcePayer], at: datetime) -> None:
        if not payers:
            return
        async with self._sessions() as session:
            for start in range(0, len(payers), 500):
                await session.execute(
                    text(
                        "INSERT INTO public.eligibility_payer_catalogue"
                        " (source, payer_id, name, eligibility, refreshed_at)"
                        " VALUES (:s, :p, :n, :e, :at)"
                        " ON CONFLICT (source, payer_id) DO UPDATE SET name = excluded.name,"
                        " eligibility = excluded.eligibility, refreshed_at = excluded.refreshed_at"
                    ),
                    [
                        {"s": source, "p": p.payer_id, "n": p.name, "e": p.eligibility, "at": at}
                        for p in payers[start : start + 500]
                    ],
                )
            await session.commit()

    async def save_rules(
        self, source: str, payer_id: str, rules: Requirements | None, at: datetime
    ) -> None:
        async with self._sessions() as session:
            await session.execute(
                text(
                    "UPDATE public.eligibility_payer_catalogue"
                    " SET rules = CAST(:r AS jsonb), rules_at = :at"
                    " WHERE source = :s AND payer_id = :p"
                ),
                {
                    "s": source,
                    "p": payer_id,
                    "r": json.dumps(rules_json(rules)) if rules is not None else None,
                    "at": at,
                },
            )
            await session.commit()

    async def rules_due(self, source: str, older_than: datetime, limit: int) -> builtins.list[str]:
        async with self._sessions() as session:
            found = await session.scalars(
                text(
                    "SELECT payer_id FROM public.eligibility_payer_catalogue"
                    " WHERE source = :s AND wanted_at IS NOT NULL"
                    " AND (rules_at IS NULL OR rules_at < :t)"
                    " ORDER BY wanted_at DESC LIMIT :l"
                ),
                {"s": source, "t": older_than, "l": limit},
            )
            return [str(x) for x in found]


class PlatformCallBudget:
    """Implements `CallBudget`: at most `per_second` and `per_day` calls per provider, across
    every process. A call over the per-second budget waits for the next second, a few
    times; over the daily budget it is refused, and the check waits."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        per_second: int,
        per_day: int,
        clock: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], Any] = asyncio.sleep,
        tries: int = 3,
    ) -> None:
        self._sessions = sessions
        self._per_second = max(1, per_second)
        self._per_day = max(1, per_day)
        self._clock = clock
        self._sleep = sleep
        self._tries = max(1, tries)

    async def _take_once(self, source: str, now: datetime) -> str:
        """`ok`, `second` (this second is full) or `day` (today is full)."""
        second = now.replace(microsecond=0)
        day = datetime(now.year, now.month, now.day, tzinfo=UTC)
        statement = text(
            "INSERT INTO public.eligibility_call_budget (source, window_kind, window_start, calls)"
            " VALUES (:s, :k, :w, 1)"
            " ON CONFLICT (source, window_kind, window_start) DO UPDATE"
            " SET calls = public.eligibility_call_budget.calls + 1"
            " WHERE public.eligibility_call_budget.calls < :limit RETURNING calls"
        )
        async with self._sessions() as session:
            took = (
                await session.execute(
                    statement, {"s": source, "k": "day", "w": day, "limit": self._per_day}
                )
            ).first()
            if took is None:
                await session.rollback()
                return "day"
            took = (
                await session.execute(
                    statement, {"s": source, "k": "second", "w": second, "limit": self._per_second}
                )
            ).first()
            if took is None:
                await session.rollback()
                return "second"
            await session.commit()
            return "ok"

    async def take(self, source: str) -> bool:
        for _ in range(self._tries):
            now = self._clock()
            outcome = await self._take_once(source, now)
            if outcome == "ok":
                return True
            if outcome == "day":
                return False
            await self._sleep(1.05 - now.microsecond / 1_000_000)
        return False

    async def prune(self, before: datetime) -> int:
        async with self._sessions() as session:
            done = await session.execute(
                text(
                    "DELETE FROM public.eligibility_call_budget WHERE"
                    " (window_kind = 'second' AND window_start < :b)"
                    " OR (window_kind = 'day' AND window_start < :d)"
                ),
                {"b": before, "d": before - timedelta(days=400)},
            )
            await session.commit()
            return int(getattr(done, "rowcount", 0) or 0)

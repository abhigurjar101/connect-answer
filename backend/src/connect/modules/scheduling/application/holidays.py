"""Holiday rules and their occurrences: the old Holiday page's repeating holidays and its
"Generate Occurrence". An occurrence is a closed day of a branch, the same hour exception a
person adds by hand, so the calendar and booking already honour it."""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.domain.holidays import (
    HolidayKind,
    HolidayRule,
    ObservedRule,
    check_years,
    clean_rule,
    observed_on,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_RULES = 200
MAX_BRANCHES = 100


class HolidayStore(Protocol):
    async def list(self, tenant_id: UUID) -> builtins.list[HolidayRule]: ...

    async def get(self, tenant_id: UUID, rule_id: UUID) -> HolidayRule | None: ...

    async def add(self, rule: HolidayRule) -> None: ...

    async def save(self, rule: HolidayRule) -> None: ...


@dataclass(frozen=True, slots=True)
class HolidayInput:
    title: str
    kind: HolidayKind
    month: int
    day: int | None = None
    weekday: int | None = None
    occurrence: int | None = None
    observed: ObservedRule = "actual"
    description: str = ""
    branch_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Occurrence:
    rule_id: UUID
    branch_id: UUID
    day: date
    added: bool
    """False: the branch already had a change of hours that day, which was kept."""


class HolidayRules:
    def __init__(
        self,
        store: HolidayStore,
        scheduling: SchedulingService,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._scheduling = scheduling
        self._now = now
        self._new_id = new_id

    async def rules(self, tenant_id: UUID) -> builtins.list[HolidayRule]:
        found = await self._store.list(tenant_id)
        return sorted(found, key=lambda r: (not r.active, r.month, r.day or 0, r.title.lower()))

    async def add(self, tenant_id: UUID, by: UUID, data: HolidayInput) -> HolidayRule:
        if len(await self._store.list(tenant_id)) >= MAX_RULES:
            raise ConflictError(f"an organization has at most {MAX_RULES} holiday rules")
        if data.branch_id is not None:
            await self._scheduling.zone_of(tenant_id, data.branch_id)
        rule = clean_rule(
            HolidayRule(
                id=self._new_id(),
                tenant_id=tenant_id,
                title=data.title,
                kind=data.kind,
                month=data.month,
                day=data.day,
                weekday=data.weekday,
                occurrence=data.occurrence,
                observed=data.observed,
                description=data.description,
                branch_id=data.branch_id,
                created_at=self._now(),
                created_by=by,
            )
        )
        await self._store.add(rule)
        return rule

    async def remove(self, tenant_id: UUID, rule_id: UUID) -> HolidayRule:
        """Kept, marked removed: it makes no more occurrences. Those made stay."""
        found = await self._store.get(tenant_id, rule_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that holiday rule was not found")
        if not found.active:
            raise ConflictError("that holiday rule is already removed")
        removed = replace(found, active=False)
        await self._store.save(removed)
        return removed

    async def generate(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        first_year: int,
        last_year: int,
        branch_ids: Sequence[UUID],
        rule_id: UUID | None = None,
    ) -> builtins.list[Occurrence]:
        """Each active rule's observed day in each year, as a closed day of each branch it is
        for: its own branch, else every branch given. A day a branch already has a change of
        hours for is left as it is, so running it again adds nothing twice."""
        years = check_years(first_year, last_year)
        branches = list(dict.fromkeys(branch_ids))
        if len(branches) > MAX_BRANCHES:
            raise ValidationError(f"at most {MAX_BRANCHES} branches at a time")
        rules = [r for r in await self._store.list(tenant_id) if r.active]
        if rule_id is not None:
            rules = [r for r in rules if r.id == rule_id]
            if not rules:
                raise NotFoundError("that holiday rule was not found")
        made: builtins.list[Occurrence] = []
        for rule in rules:
            targets = [rule.branch_id] if rule.branch_id is not None else branches
            for branch_id in targets:
                for year in years:
                    day = observed_on(rule, year)
                    if day is None:
                        continue
                    existing = await self._scheduling.hour_exceptions(
                        tenant_id, "branch", branch_id, day, day
                    )
                    if existing:
                        made.append(Occurrence(rule.id, branch_id, day, added=False))
                        continue
                    await self._scheduling.add_hour_exception(
                        tenant_id, by, "branch", branch_id, day=day, stretches=(), reason=rule.title
                    )
                    made.append(Occurrence(rule.id, branch_id, day, added=True))
        return made
